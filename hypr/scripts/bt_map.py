"""Bluetooth Message Access (MAP) client for messages.py: reads and sends the phone's SMS over BlueZ's obexd.

The phone (paired, with the Message Access Server profile) is the MAP server. obexd is the client side; it also
runs the notification server the phone reports new and sent messages to, and those show up as new Message1
objects in our session, which triggers a sync. Everything is asynchronous on the GLib main loop.

Sending: PushMessage only hands the message to the phone. The phone then reports it as a new message in its
outbox or sent folder, and later as sending-success or -failure (and delivery-success or -failure if delivery
reports are on), which arrive here as message-added and message-status.
"""
import contextlib
import os
import re
import tempfile
import time

from gi.repository import Gio, GLib, GObject

BLUEZ, OBEX = "org.bluez", "org.bluez.obex"
MAS_UUID = "00001132-0000-1000-8000-00805f9b34fb"
FOLDERS = ("inbox", "sent")
FIRST_SYNC = 1000  # messages per folder on the very first sync
LATER_SYNC = 50  # and on later ones
RETRY_S = 60  # reconnect attempts while the phone is away
POLL_S = 600  # sync now and then in case an event got lost

SEND_EVENTS = ("sending-success", "sending-failure", "delivery-success", "delivery-failure")

DISCONNECTED, CONNECTING, CONNECTED, UNPAIRED = "disconnected", "connecting", "connected", "unpaired"


def parse_time(stamp):
    """MAP timestamps are the phone's local time, YYYYMMDDTHHMMSS."""
    try:
        return time.mktime(time.strptime(str(stamp)[:15], "%Y%m%dT%H%M%S"))
    except ValueError:
        return time.time()


def discard(path):
    """obexd deletes the file of a failed download itself."""
    with contextlib.suppress(FileNotFoundError):
        os.unlink(path)


def bmessage_text(data):
    """The text of a bMessage. MMS bodies are MIME, so only their text/plain parts are kept."""
    parts = re.findall(r"BEGIN:MSG\r?\n(.*?)\r?\nEND:MSG", data, re.S)
    if not parts:
        return None
    body = "\n".join(parts)
    if re.search(r"^Content-Type:", body, re.M | re.I):
        texts = []
        for chunk in re.split(r"\r?\n--\S+", body):
            head, _, content = chunk.partition("\r\n\r\n") if "\r\n\r\n" in chunk else chunk.partition("\n\n")
            if re.search(r"Content-Type:\s*text/plain", head, re.I):
                texts.append(content.strip())
        return "\n".join(t for t in texts if t)
    return body


def bmessage(number, text):
    msg = f"BEGIN:MSG\r\n{text}\r\nEND:MSG\r\n"
    return ("BEGIN:BMSG\r\nVERSION:1.0\r\nSTATUS:READ\r\nTYPE:SMS_GSM\r\nFOLDER:telecom/msg/outbox\r\n"
            f"BEGIN:BENV\r\nBEGIN:VCARD\r\nVERSION:2.1\r\nN:\r\nTEL:{number}\r\nEND:VCARD\r\n"
            f"BEGIN:BBODY\r\nCHARSET:UTF-8\r\nLENGTH:{len(msg.encode())}\r\n{msg}END:BBODY\r\nEND:BENV\r\nEND:BMSG\r\n")


class MapClient(GObject.Object):
    """Signals: state-changed(); messages(list of message dicts, bool first) after each sync;
    message-added(id, folder) when the phone reports a message; message-status(id, one of SEND_EVENTS)."""

    __gsignals__ = {
        "state-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "messages": (GObject.SignalFlags.RUN_FIRST, None, (object, bool)),
        "message-added": (GObject.SignalFlags.RUN_FIRST, None, (str, str)),
        "message-status": (GObject.SignalFlags.RUN_FIRST, None, (str, str)),
    }

    def __init__(self):
        super().__init__()
        self.system = Gio.bus_get_sync(Gio.BusType.SYSTEM)
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        self.state = DISCONNECTED
        self.phone = None  # (device path, address, name)
        self.session = None  # obexd session object path
        self.since = None  # newest message time seen, for incremental syncs
        self.listed = set()  # message objects that exist in this session
        self.syncing = self.resync = False
        self.sync_waiters = []  # called after the next complete sync (or when the session is lost)
        self.running_waiters = []  # those of the sync that is running
        self.transfers = {}  # transfer path -> callback(ok)
        self.finished = {}  # transfers that ended before their call returned
        self.fetch_queue = []
        self.fetching = False
        self.retry = 0
        self.bus.signal_subscribe(OBEX, "org.freedesktop.DBus.ObjectManager", None, None, None,
                                  Gio.DBusSignalFlags.NONE, self.on_obex_objects)
        self.bus.signal_subscribe(OBEX, "org.freedesktop.DBus.Properties", "PropertiesChanged", None,
                                  "org.bluez.obex.Transfer1", Gio.DBusSignalFlags.NONE, self.on_transfer)
        self.bus.signal_subscribe(OBEX, "org.freedesktop.DBus.Properties", "PropertiesChanged", None,
                                  "org.bluez.obex.Message1", Gio.DBusSignalFlags.NONE, self.on_message_changed)
        self.system.signal_subscribe(BLUEZ, "org.freedesktop.DBus.Properties", "PropertiesChanged", None,
                                     "org.bluez.Device1", Gio.DBusSignalFlags.NONE, self.on_device)
        GLib.timeout_add_seconds(POLL_S, self.on_poll)

    # Plumbing

    def call(self, bus, name, path, iface, method, args, reply_type, done=None, fail=None):
        def finish(conn, result):
            try:
                value = conn.call_finish(result).unpack()
            except GLib.Error as error:
                if fail:
                    fail(error)
                return
            if done:
                done(*value)
        bus.call(name, path, iface, method, args, GLib.VariantType(reply_type) if reply_type else None,
                 Gio.DBusCallFlags.NONE, 120000, None, finish)

    def obex(self, path, iface, method, args, reply_type, done=None, fail=None):
        self.call(self.bus, OBEX, path, iface, method, args, reply_type, done,
                  fail or (lambda error: self.on_error(method, error)))

    def set_state(self, state):
        if state != self.state:
            self.state = state
            self.emit("state-changed")

    def on_error(self, method, error):
        print(f"bt_map: {method}: {error.message}", flush=True)
        self.drop_session()

    # Finding and connecting to the phone

    def start(self, since=None):
        self.since = since
        self.find_phone()

    def find_phone(self):
        def found(objects):
            for path, ifaces in objects.items():
                dev = ifaces.get("org.bluez.Device1")
                if dev and dev.get("Paired") and MAS_UUID in dev.get("UUIDs", []):
                    self.phone = (path, dev["Address"], dev.get("Alias") or dev.get("Name") or "Phone")
                    self.open_session()
                    return
            self.set_state(UNPAIRED)
            self.schedule_retry()
        self.call(self.system, BLUEZ, "/", "org.freedesktop.DBus.ObjectManager", "GetManagedObjects", None,
                  "(a{oa{sa{sv}}})", found, lambda e: (self.set_state(UNPAIRED), self.schedule_retry()))

    def open_session(self):
        if self.session or self.state == CONNECTING:
            return
        self.set_state(CONNECTING)

        def opened(path):
            self.session = path
            self.listed.clear()
            self.obex(path, "org.bluez.obex.MessageAccess1", "SetFolder", GLib.Variant("(s)", ("telecom/msg",)),
                      None, lambda: (self.set_state(CONNECTED), self.sync()))

        def failed(_error):
            self.set_state(DISCONNECTED)
            self.schedule_retry()
        self.obex("/org/bluez/obex", "org.bluez.obex.Client1", "CreateSession",
                  GLib.Variant("(sa{sv})", (self.phone[1], {"Target": GLib.Variant("s", "map")})), "(o)",
                  opened, failed)

    def schedule_retry(self):
        if not self.retry:
            self.retry = GLib.timeout_add_seconds(RETRY_S, self.on_retry)

    def on_retry(self):
        self.retry = 0
        if not self.session:
            self.find_phone() if not self.phone else self.open_session()
        return GLib.SOURCE_REMOVE

    def drop_session(self):
        if self.session:
            path, self.session = self.session, None
            self.call(self.bus, OBEX, "/org/bluez/obex", "org.bluez.obex.Client1", "RemoveSession",
                      GLib.Variant("(o)", (path,)), None)
        self.syncing = False
        self.fetch_queue.clear()
        self.fetching = False
        self.set_state(DISCONNECTED)
        self.schedule_retry()
        waiters, self.sync_waiters, self.running_waiters = self.running_waiters + self.sync_waiters, [], []
        for done in waiters:
            done()

    def on_device(self, _conn, _sender, path, _iface, _signal, params):
        changed = params.unpack()[1]
        if self.phone and path == self.phone[0] and changed.get("Connected") and not self.session:
            GLib.timeout_add_seconds(2, lambda: self.open_session() or GLib.SOURCE_REMOVE)  # let profiles settle

    def on_obex_objects(self, _conn, _sender, _path, _iface, signal, params):
        if signal == "InterfacesRemoved":
            if params.unpack()[0] == self.session:
                self.session = None
                self.drop_session()
        elif signal == "InterfacesAdded":
            path, ifaces = params.unpack()
            if self.session and path.startswith(self.session + "/message") and path not in self.listed \
                    and "org.bluez.obex.Message1" in ifaces:
                folder = ifaces["org.bluez.obex.Message1"].get("Folder", "").rstrip("/").rsplit("/", 1)[-1]
                self.emit("message-added", path.rsplit("message", 1)[-1], folder.lower())
                self.sync()  # a message the phone told us about

    def on_message_changed(self, _conn, _sender, path, _iface, _signal, params):
        status = params.unpack()[1].get("Status")
        if status in SEND_EVENTS and self.session and path.startswith(self.session + "/message"):
            self.emit("message-status", path.rsplit("message", 1)[-1], status)

    def on_poll(self):
        if self.session:
            self.sync()
        return GLib.SOURCE_CONTINUE

    # Listing messages

    def sync(self, done=None):
        """List the newest messages; done() is called once a sync that started after this call has ended."""
        if not self.session:
            if done:
                done()
            return
        if done:
            self.sync_waiters.append(done)
        if self.syncing:
            self.resync = True
            return
        self.syncing, self.resync = True, False
        first = self.since is None
        # The phone lists newest first and rejects the PeriodBegin filter, so later syncs take the newest few
        base = {"MaxCount": GLib.Variant("q", FIRST_SYNC if first else LATER_SYNC),
                "SubjectLength": GLib.Variant("y", 255)}
        # Unread messages of any age too, so they exist in this session and can be marked read
        queries = [(f, base) for f in FOLDERS] + ([] if first else [("inbox", {
            "MaxCount": GLib.Variant("q", 200), "SubjectLength": GLib.Variant("y", 255),
            "Read": GLib.Variant("b", False)})])
        found = []
        self.running_waiters, self.sync_waiters = self.sync_waiters, []

        def step():
            if not queries:
                return finish()
            folder, filters = queries.pop(0)
            self.obex(self.session, "org.bluez.obex.MessageAccess1", "ListMessages",
                      GLib.Variant("(sa{sv})", (folder, filters)), "(a{oa{sv}})",
                      lambda listing: (found.extend(self.parse(listing, folder)), step()))

        def finish():
            self.syncing = False
            if found:
                self.since = max([self.since or 0] + [m["time"] for m in found])
            self.emit("messages", found, first)
            waiters, self.running_waiters = self.running_waiters, []
            for done in waiters:
                done()
            if self.resync:
                self.sync()
        step()

    def parse(self, listing, folder):
        out = []
        for path, p in listing.items():
            self.listed.add(path)
            incoming = folder == "inbox"
            text = p.get("Subject", "")
            out.append({
                "id": path.rsplit("message", 1)[-1],
                "incoming": incoming,
                "address": p.get("SenderAddress" if incoming else "RecipientAddress", ""),
                "name": p.get("Sender" if incoming else "Recipient", ""),
                "time": parse_time(p.get("Timestamp", "")),
                "text": text,
                "mms": p.get("Type") == "mms",
                "read": bool(p.get("Read", True)),
                # The listing's subject is the text with line breaks and some characters changed or cut off
                "partial": int(p.get("Size", 0)) != len(text.encode()),
            })
        return out

    # Single messages

    def message_path(self, mid):
        path = f"{self.session}/message{mid}"
        return path if self.session and path in self.listed else None

    def fetch(self, mid, done):
        """Download the full text of a listed message; done(text or None) is called later."""
        self.fetch_queue.append((mid, done, 0))
        if not self.fetching:
            self.next_fetch()

    def next_fetch(self):
        while self.fetch_queue:
            mid, done, tries = self.fetch_queue.pop(0)
            if path := self.message_path(mid):
                break
            done(None)
        else:
            self.fetching = False
            return
        self.fetching = True
        fd, target = tempfile.mkstemp(prefix="map-", dir=os.environ.get("XDG_RUNTIME_DIR"))
        os.close(fd)

        def ended(ok):
            text = None
            try:
                with open(target, encoding="utf-8", errors="replace") as f:
                    text = bmessage_text(f.read()) if ok else None
            except OSError:
                pass
            discard(target)
            done(text)
            self.next_fetch()

        def failed(_error):  # the phone is sometimes briefly busy after the previous transfer
            discard(target)
            if tries < 2:
                self.fetch_queue.insert(0, (mid, done, tries + 1))
                GLib.timeout_add(1000, lambda: self.next_fetch() or GLib.SOURCE_REMOVE)
            else:
                done(None)
                self.next_fetch()
        self.obex(path, "org.bluez.obex.Message1", "Get", GLib.Variant("(sb)", (target, False)),
                  "(oa{sv})", lambda transfer, _p: self.watch(transfer, ended), failed)

    def mark_read(self, mid):
        if path := self.message_path(mid):
            self.obex(path, "org.freedesktop.DBus.Properties", "Set",
                      GLib.Variant("(ssv)", ("org.bluez.obex.Message1", "Read", GLib.Variant("b", True))), None,
                      fail=lambda e: None)

    def send(self, number, text, done):
        """Hand an SMS to the phone; done(ok) once it has it (the phone then sends it and lists it in sent)."""
        if not self.session:
            done(False)
            return
        fd, source = tempfile.mkstemp(prefix="map-", suffix=".bmsg", dir=os.environ.get("XDG_RUNTIME_DIR"))
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(bmessage(number, text))

        def ended(ok):
            discard(source)
            done(ok)

        def failed(_error):
            discard(source)
            done(False)
        self.obex(self.session, "org.bluez.obex.MessageAccess1", "PushMessage",
                  GLib.Variant("(ssa{sv})", (source, "outbox", {"Charset": GLib.Variant("s", "utf8")})),
                  "(oa{sv})", lambda transfer, _p: self.watch(transfer, ended), failed)

    # Transfers (Get and PushMessage) finish asynchronously

    def watch(self, transfer, done):
        if transfer in self.finished:
            done(self.finished.pop(transfer))
        else:
            self.transfers[transfer] = done

    def on_transfer(self, _conn, _sender, path, _iface, _signal, params):
        status = params.unpack()[1].get("Status")
        if status not in ("complete", "error"):
            return
        ok = status == "complete"
        if done := self.transfers.pop(path, None):
            done(ok)
        elif self.session and path.startswith(self.session):
            self.finished[path] = ok
