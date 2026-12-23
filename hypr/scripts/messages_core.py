"""What the Messages service (messages_service.py) and its two front ends, the window (messages.py) and the
terminal version (messages_tui.py), share: the D-Bus interface and a client for it, grouping, ordering, labels.

A message is a dict: id (the phone's MAP handle, or "pending-<n>" while we send it), incoming, address, name,
time (seconds), text, read, mms, partial (only part of the text is known), and for outgoing ones status
(our queue: queued, sending, sent or failed) and delivery (the phone's report: delivered or failed).
"""
import json
import os
import re
import subprocess
import sys
import time
from datetime import date, datetime
from pathlib import Path

from gi.repository import Gio, GLib

APP_ID = "dev.jasper.messages"  # the window; also names the data and cache folders
SERVICE_NAME = "dev.jasper.messages.Service"
SERVICE = Path(__file__).resolve().parent / "messages_service.py"
OBJECT_PATH = "/dev/jasper/messages"
INTERFACE = "dev.jasper.Messages1"
INTERFACE_XML = f"""
<node>
  <interface name="{INTERFACE}">
    <method name="Snapshot"><arg type="s" direction="out" name="json"/></method>
    <method name="Send"><arg type="s" name="address"/><arg type="s" name="text"/></method>
    <method name="MarkRead"><arg type="s" name="conversation"/></method>
    <method name="Retry"><arg type="s" name="id"/></method>
    <method name="Delete"><arg type="s" name="id"/></method>
    <method name="Pin"><arg type="s" name="conversation"/><arg type="b" name="pinned"/></method>
    <!-- The conversation the caller shows in a focused window ("" for none): no notifications for it -->
    <method name="Viewing"><arg type="s" name="conversation"/></method>
    <signal name="Changed"/>
  </interface>
</node>
"""

# The phone's handles are (type << 56) | the row id in its SMS or MMS table, so they count up per type
HANDLE_ID_MASK = (1 << 56) - 1


def order_key(m):
    """Oldest first; same-second messages in the phone's own order. Ours that the phone hasn't listed yet go
    last, in the order typed: once sent, the phone dates them when it sent them, which is after anything
    already listed."""
    if m["id"].startswith("pending-"):
        return (float("inf"), 1, 0, m.get("seq", 0))
    try:
        handle = int(m["id"])
    except ValueError:
        return (m["time"], 0, 0, 0)
    return (m["time"], 0, handle >> 56, handle & HANDLE_ID_MASK)


def conversation_key(address):
    """Group messages by the other phone number: the last 10 digits, so +1 647… and 647… match."""
    digits = re.sub(r"\D", "", address)
    return digits[-10:] if len(digits) >= 10 else (digits or address.strip().lower())


def format_number(address):
    digits = re.sub(r"\D", "", address)
    if len(digits) == 11 and digits[0] == "1":
        return f"+1 {digits[1:4]}-{digits[4:7]}-{digits[7:]}"
    if len(digits) == 10:
        return f"{digits[:3]}-{digits[3:6]}-{digits[6:]}"
    return address


def clean_number(text):
    """A typed phone number as digits (and a leading +), or None if it has no digits."""
    number = re.sub(r"[^\d+]", "", text)
    return number if re.sub(r"\D", "", number) else None


def short_time(seconds):
    moment = datetime.fromtimestamp(seconds)
    age = date.today() - moment.date()
    if age.days == 0:
        return moment.strftime("%H:%M")
    if age.days == 1:
        return "Yesterday"
    if age.days < 7:
        return moment.strftime("%a")
    return moment.strftime("%b %-d") if moment.year == date.today().year else moment.strftime("%b %-d, %Y")


def day_title(day):
    age = (date.today() - day).days
    if age == 0:
        return "Today"
    if age == 1:
        return "Yesterday"
    return day.strftime("%A, %B %-d") + ("" if day.year == date.today().year else day.strftime(", %Y"))


def loose(text):
    return re.sub(r"\s+", " ", text).strip()


def same_text(ours, listed):
    """Whether the phone's copy of a message is ours. Its listing changes line breaks and some characters
    (emoji) and cuts long texts off, so only letters and digits are compared, and a cut-off copy matches."""
    a, b = (re.sub(r"\W+", "", t).lower() for t in (ours, listed))
    return not a or not b or a == b or a.startswith(b) or b.startswith(a)


def body(m):
    return m["text"] or ("Picture message" if m.get("mms") else "")


def status_label(m, connected):
    """The line under an outgoing message that isn't simply sent, or None."""
    status = m.get("status")
    if status == "queued":
        return "Queued" if connected else "Waiting for phone"
    if status == "sending":
        return "Sending…"
    if status == "failed":
        return "Not sent"
    if m.get("delivery") == "failed":
        return "Not delivered"
    return None


def blocked_by(m, messages):
    """For a queued message, the earlier one to the same person it waits for (failed or unconfirmed), so
    messages always arrive in the order they were typed."""
    key = conversation_key(m["address"])
    for other in messages:
        if other is m:
            return None
        if other.get("status") in ("sending", "failed") and conversation_key(other["address"]) == key:
            return other
    return None


class Conversation:
    def __init__(self, key):
        self.key = key
        self.messages = []
        self.address = ""
        self.name = ""
        self.pinned = False

    @property
    def title(self):
        return self.name or format_number(self.address)

    @property
    def last(self):
        return self.messages[-1] if self.messages else None

    def unread(self):
        return [m for m in self.messages if m["incoming"] and not m["read"]]

    def last_delivered(self):
        """The newest outgoing message, if the phone reported it delivered (shown as "Delivered")."""
        outgoing = [m for m in self.messages if not m["incoming"]]
        return outgoing[-1] if outgoing and outgoing[-1].get("delivery") == "delivered" else None


def group(messages, pinned=()):
    """Conversations, pinned ones first, then newest first; each with its messages oldest first."""
    by_key = {}
    for m in sorted(messages, key=order_key):
        if not m["address"]:
            continue
        key = conversation_key(m["address"])
        c = by_key.setdefault(key, Conversation(key))
        c.messages.append(m)
        c.address = m["address"]
        if m["name"] and conversation_key(m["name"]) != key:
            c.name = m["name"]
    for c in by_key.values():
        c.pinned = c.key in pinned
    return sorted(by_key.values(), key=lambda c: (c.pinned, max(m["time"] for m in c.messages)), reverse=True)


def show_time(m, following):
    """Whether a message gets a time line under it: at the end of a run from one side, or before a gap."""
    return not following or following["incoming"] != m["incoming"] or following["time"] - m["time"] > 600


def write_private(path, data):
    """Write a file only the user can read, atomically."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    tmp.replace(path)


class Client:
    """The Messages service, over D-Bus. Calls start it if needed (D-Bus activation, see install.sh); start()
    also works without that. changed() follows every change, presence(bool) the service starting and stopping.
    """

    def __init__(self, changed, presence):
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        self.bus.signal_subscribe(SERVICE_NAME, INTERFACE, "Changed", OBJECT_PATH, None,
                                  Gio.DBusSignalFlags.NONE, lambda *_: changed())
        Gio.bus_watch_name_on_connection(self.bus, SERVICE_NAME, Gio.BusNameWatcherFlags.NONE,
                                         lambda *_: presence(True), lambda *_: presence(False))

    def dbus(self, method, args, reply):
        return self.bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                                  method, args, GLib.VariantType(reply), Gio.DBusCallFlags.NONE, 10000, None)

    def running(self):
        return self.dbus("NameHasOwner", GLib.Variant("(s)", (SERVICE_NAME,)), "(b)").unpack()[0]

    def start(self):
        """Start the service if it isn't running and wait for it; False if it won't start."""
        if self.running():
            return True
        try:
            self.dbus("StartServiceByName", GLib.Variant("(su)", (SERVICE_NAME, 0)), "(u)")
            return True
        except GLib.Error:  # not installed as a D-Bus service: run it directly
            subprocess.Popen([sys.executable, str(SERVICE)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        for _ in range(50):
            time.sleep(0.2)
            if self.running():
                return True
        return False

    def call(self, method, signature=None, *args):
        """(result, None), or (None, error message)."""
        try:
            reply = self.bus.call_sync(SERVICE_NAME, OBJECT_PATH, INTERFACE, method,
                                       GLib.Variant(signature, args) if signature else None, None,
                                       Gio.DBusCallFlags.NONE, 5000, None)
            return reply.unpack(), None
        except GLib.Error as error:
            return None, Gio.DBusError.strip_remote_error(error) or error.message

    def snapshot(self):
        """{state, phone, messages} (state is bt_map's, or "gone" if the service isn't there), or an error."""
        result, error = self.call("Snapshot")
        return json.loads(result[0]) if result else None, error
