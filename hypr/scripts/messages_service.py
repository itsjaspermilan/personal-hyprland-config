#!/usr/bin/env python3
"""The Messages service: the phone's SMS over Bluetooth (bt_map.py does the talking), for the window
(messages.py) and the terminal version (messages_tui.py), which both use its D-Bus interface
(messages_core.INTERFACE on dev.jasper.messages.Service). It runs from login so new texts pop up as notifications,
and D-Bus starts it when a front end needs it before that. There is one Bluetooth connection, however many front ends.

Messages are kept in ~/.local/share/dev.jasper.messages/messages.json (readable only by the user), so the
history is there while the phone is away. Messages written while it is away wait in the same file and go out,
in order, once it is back.

Needs python-gobject and bluez (obexd), and the phone paired with "Text messages" allowed.
"""
import json
import sys
import time
from pathlib import Path

from gi.repository import Gio, GLib

import bt_map
import emoji_codes
from messages_core import (APP_ID, INTERFACE, INTERFACE_XML, OBJECT_PATH, SERVICE_NAME, blocked_by, body,
                           clean_number, conversation_key, format_number, group, loose, order_key, same_text,
                           write_private)

STORE = Path(GLib.get_user_data_dir()) / APP_ID / "messages.json"
WINDOW = Path(__file__).resolve().parent / "messages.py"
NOTIFY_WINDOW_S = 24 * 3600  # only notify about messages younger than this
FULL_TEXT_WAIT_S = 10  # how long a notification waits for the full text (the listing mangles emoji)
SEND_TIMEOUT_S = 120  # a message the phone hasn't confirmed or listed as sent by then has failed
CHECK_AFTER_S = (5, 20, 60)  # look for a pushed message in the phone's sent folder this long after
PUSH_TRIES = 3  # attempts to hand a message to the phone before it counts as failed
CLOCK_SLACK_S = 120  # the phone's and the laptop's clocks may disagree a little


class Store:
    """Every message seen, by its MAP handle, plus ours that the phone hasn't listed as sent yet (pending)."""

    def __init__(self):
        self.messages = {}
        self.pending = []
        self.save_timer = 0
        try:
            data = json.loads(STORE.read_text())
        except (OSError, ValueError):
            data = {}
        self.messages = {m["id"]: m for m in data.get("messages", [])}
        self.pending = sorted(data.get("pending", []), key=lambda p: p["seq"])
        self.pinned = list(data.get("pinned", []))  # conversation keys
        self.next_seq = max((p["seq"] for p in self.pending), default=0) + 1

    def save_soon(self):
        if not self.save_timer:
            self.save_timer = GLib.timeout_add_seconds(2, self.save)

    def save(self):
        if self.save_timer:
            GLib.source_remove(self.save_timer)
            self.save_timer = 0
        write_private(STORE, {"messages": list(self.messages.values()), "pending": self.pending,
                              "pinned": self.pinned})
        return GLib.SOURCE_REMOVE

    @property
    def newest(self):
        return max((m["time"] for m in self.messages.values()), default=None)

    def all(self):
        return list(self.messages.values()) + self.pending

    def find(self, mid):
        return self.messages.get(mid) or next((p for p in self.pending if p["id"] == mid), None)

    def merge(self, found):
        """Add or update listed messages; returns the ones not seen before."""
        new = []
        for m in found:
            old = self.messages.get(m["id"])
            if old:
                old["read"] = old["read"] or m["read"]
                old["name"] = m["name"] or old["name"]
            else:
                self.messages[m["id"]] = m
                new.append(m)
        if found:
            self.save_soon()
        return new

    def pin(self, key, pinned):
        if pinned and key not in self.pinned:
            self.pinned.append(key)
        elif not pinned and key in self.pinned:
            self.pinned.remove(key)
        else:
            return
        self.save_soon()

    def conversations(self):
        return group(self.all(), self.pinned)


class Outbox:
    """Sends our messages one at a time, in the order they were written, and makes sure each really went out.

    A message is queued until the phone is connected and every earlier message to the same person has gone
    out (so they arrive in order), then pushed to the phone. Pushing is retried if the phone didn't take it,
    after checking it really didn't. Once pushed, it counts as sent when the phone reports sending-success or
    lists it in its sent folder; a sending-failure, or neither within SEND_TIMEOUT_S, makes it failed, which
    holds back later messages to that person until it is retried or deleted. Everything survives restarts.
    """

    def __init__(self, store, map_, changed, failed):
        self.store, self.map, self.changed, self.failed = store, map_, changed, failed
        self.pushing = None
        map_.connect("state-changed", lambda *_: self.pump())
        map_.connect("message-added", self.on_added)
        map_.connect("message-status", self.on_status)

    def update(self):
        self.store.save()
        self.changed()

    def add(self, address, text):
        p = {"id": f"pending-{self.store.next_seq}", "seq": self.store.next_seq, "incoming": False,
             "address": address, "name": "", "time": time.time(), "text": text, "read": True,
             "status": "queued", "tries": 0}
        self.store.next_seq += 1
        self.store.pending.append(p)
        self.update()
        self.pump()

    def retry(self, mid):
        p = next((p for p in self.store.pending if p["id"] == mid and p["status"] == "failed"), None)
        if p:
            p["status"], p["tries"] = "queued", 0
            self.update()
            self.pump()

    def delete(self, mid):
        p = next((p for p in self.store.pending if p["id"] == mid and p["status"] in ("queued", "failed")), None)
        if p:
            self.store.pending.remove(p)
            self.update()
            self.pump()

    def pump(self):
        if self.pushing or self.map.state != bt_map.CONNECTED:
            return
        for p in self.store.pending:
            if p["status"] == "queued" and not blocked_by(p, self.store.pending):
                self.push(p)
                return

    def push(self, p):
        self.pushing = p
        p["status"], p["pushed"] = "sending", time.time()
        p.setdefault("first_pushed", p["pushed"])
        p["tries"] += 1
        p.pop("handle", None)
        self.update()
        self.map.send(p["address"], p["text"], lambda ok: self.pushed(p, ok))

    def pushed(self, p, ok):
        self.pushing = None
        if p in self.store.pending:
            if ok:
                self.watch(p)
            else:  # it may have got it anyway, so look before pushing it again
                self.map.sync(lambda: self.after_failed_push(p))
        self.pump()

    def watch(self, p):
        """The phone has it; now make sure it sends it."""
        for delay in CHECK_AFTER_S + (SEND_TIMEOUT_S + 1,):
            GLib.timeout_add_seconds(delay, self.check, p)

    def after_failed_push(self, p):
        if p in self.store.pending and p["status"] == "sending":
            if "handle" in p:  # the phone put it in its outbox after all: pushing again would send it twice
                self.watch(p)
            elif p["tries"] < PUSH_TRIES:
                p["status"] = "queued"
                self.update()
                GLib.timeout_add_seconds(2 * p["tries"], lambda: self.pump() or GLib.SOURCE_REMOVE)
            else:
                self.fail(p)

    def check(self, p):
        if p in self.store.pending and p["status"] in ("sending", "sent"):
            self.map.sync()  # matched or expired in found()
        return GLib.SOURCE_REMOVE

    def fail(self, p):
        p["status"] = "failed"
        self.update()
        self.failed(p)
        self.pump()

    def on_added(self, _map, mid, folder):
        """The phone announces a message in its outbox or sent folder right after a push: likely ours."""
        if folder in ("outbox", "sent"):
            linked = {p.get("handle") for p in self.store.pending}
            if mid not in linked:
                p = next((p for p in self.store.pending if p["status"] == "sending" and "handle" not in p
                          and time.time() - p["pushed"] < SEND_TIMEOUT_S), None)
                if p:
                    p["handle"] = mid
                    self.store.save()

    def on_status(self, _map, mid, status):
        p = next((p for p in self.store.pending if p.get("handle") == mid), None)
        m = p or self.store.messages.get(mid)
        if not m:
            return
        if status == "sending-success" and p and p["status"] in ("sending", "failed"):
            p["status"] = "sent"
            self.map.sync()
        elif status == "sending-failure" and p and p["status"] in ("sending", "sent"):
            self.fail(p)
            return
        elif status.startswith("delivery-"):
            m["delivery"] = "delivered" if status == "delivery-success" else "failed"
        self.update()
        self.pump()

    def found(self, listed, new):
        """After a sync: take pending messages the phone lists as sent off the queue, and fail stale ones."""
        new_ids = {m["id"] for m in new}
        handles = {p.get("handle") for p in self.store.pending}
        changed = False
        for m in sorted(listed, key=order_key):
            if m["incoming"] or (m["id"] not in new_ids and m["id"] not in handles):
                continue
            key = conversation_key(m["address"])
            candidates = [p for p in self.store.pending if "pushed" in p
                          and conversation_key(p["address"]) == key]
            p = next((p for p in candidates if p.get("handle") == m["id"]), None) or next(
                (p for p in candidates if same_text(p["text"], m["text"])
                 and m["time"] >= p["first_pushed"] - CLOCK_SLACK_S), None)
            if p:  # a failed or retried one that went out after all counts too, so it isn't sent twice
                self.store.pending.remove(p)
                stored = self.store.messages.get(m["id"], m)
                if p.get("delivery"):
                    stored["delivery"] = p["delivery"]
                changed = True
        if self.map.state == bt_map.CONNECTED:
            for p in list(self.store.pending):
                if p["status"] == "sending" and p is not self.pushing \
                        and time.time() - p["pushed"] > SEND_TIMEOUT_S:
                    self.fail(p)
                    changed = True
        if changed:
            self.update()
            self.pump()


class Service(Gio.Application):
    def __init__(self):
        super().__init__(application_id=SERVICE_NAME, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.store = None
        self.map = None
        self.outbox = None
        self.bus = None
        self.bus_ids = []
        self.viewers = {}  # D-Bus caller -> conversation it shows in a focused window
        self.requested = set()  # messages whose full text is being fetched
        self.held = {}  # conversation key -> ids of new messages its notification waits on for their full text
        self.hold_timers = {}  # conversation key -> the timeout that notifies anyway
        self.changed_queued = False

    # D-Bus

    def do_dbus_register(self, connection, object_path):
        Gio.Application.do_dbus_register(self, connection, object_path)
        info = Gio.DBusNodeInfo.new_for_xml(INTERFACE_XML).interfaces[0]
        self.bus = connection
        self.bus_ids.append(connection.register_object(OBJECT_PATH, info, self.on_dbus_call, None, None))
        # A front end that quits or crashes no longer shows anything
        self.bus_ids.append(connection.signal_subscribe(
            "org.freedesktop.DBus", "org.freedesktop.DBus", "NameOwnerChanged", "/org/freedesktop/DBus", None,
            Gio.DBusSignalFlags.NONE, lambda *a: self.viewers.pop(a[5][0], None) if not a[5][2] else None))
        return True

    def do_dbus_unregister(self, connection, object_path):
        connection.unregister_object(self.bus_ids[0])
        connection.signal_unsubscribe(self.bus_ids[1])
        self.bus_ids.clear()
        Gio.Application.do_dbus_unregister(self, connection, object_path)

    def on_dbus_call(self, _conn, sender, _path, _iface, method, params, invocation):
        args = params.unpack()
        if method == "Snapshot":
            phone = self.map.phone[2] if self.map.phone else None
            snapshot = {"state": self.map.state, "phone": phone, "messages": self.store.all(),
                        "pinned": self.store.pinned}
            invocation.return_value(GLib.Variant("(s)", (json.dumps(snapshot),)))
            return
        if method == "Send":
            address, text = clean_number(args[0]), emoji_codes.replace_codes(args[1].strip())
            if not address or not text:
                invocation.return_dbus_error(f"{INTERFACE}.Invalid", "Needs a phone number and some text")
                return
            self.outbox.add(address, text)
        elif method == "MarkRead":
            self.mark_read(args[0])
        elif method == "Retry":
            self.outbox.retry(args[0])
        elif method == "Delete":
            self.outbox.delete(args[0])
        elif method == "Pin":
            self.store.pin(*args)
            self.queue_changed()
        elif method == "Viewing":
            if args[0]:
                self.viewers[sender] = args[0]
                self.withdraw_notification(f"failed-{args[0]}")
            else:
                self.viewers.pop(sender, None)
        invocation.return_value(None)

    # Starting

    def do_startup(self):
        Gio.Application.do_startup(self)
        self.hold()
        for name, callback in (("open", lambda _a, key: self.open_window(key.get_string())),
                               ("mark-read", lambda _a, key: self.mark_read(key.get_string()))):
            action = Gio.SimpleAction.new(name, GLib.VariantType("s"))
            action.connect("activate", callback)
            self.add_action(action)
        self.store = Store()
        self.map = bt_map.MapClient()
        self.outbox = Outbox(self.store, self.map, self.queue_changed, self.notify_failed)
        self.map.connect("state-changed", self.on_state)
        self.map.connect("messages", self.on_messages)
        self.map.start(self.store.newest)

    def do_activate(self):
        pass  # started again (at login, or by hand) while running: nothing to do

    def do_shutdown(self):
        if self.store.save_timer:
            self.store.save()
        Gio.Application.do_shutdown(self)

    def open_window(self, key):
        """A notification was clicked: open the window on that conversation."""
        GLib.spawn_async([sys.executable, str(WINDOW), "--open", key],
                         flags=GLib.SpawnFlags.STDOUT_TO_DEV_NULL | GLib.SpawnFlags.STDERR_TO_DEV_NULL)

    # From the phone

    def on_state(self, map_):
        if map_.state == bt_map.CONNECTED:
            self.requested.clear()  # fetches queued in a lost session were dropped
        self.queue_changed()

    def on_messages(self, _map, found, first):
        # Read here while the phone was away: tell it now that it lists them
        for m in found:
            if m["incoming"] and not m["read"] and self.store.messages.get(m["id"], {}).get("read"):
                self.map.mark_read(m["id"])
        new = self.store.merge(found)
        self.outbox.found(found, new)
        for m in sorted(self.store.messages.values(), key=order_key, reverse=True):
            if m.get("partial") and m["id"] not in self.requested:
                self.requested.add(m["id"])
                self.map.fetch(m["id"], lambda text, m=m: self.on_full_text(m, text))
        if not first:
            self.notify_new(new)
        self.queue_changed()

    def on_full_text(self, m, text):
        if text is not None:
            m["text"], m["partial"] = text, False
            self.store.save_soon()
            self.queue_changed()
        for key, waiting in list(self.held.items()):
            waiting.discard(m["id"])
            if not waiting:
                self.release(key)

    def notify_new(self, new):
        fresh = [m for m in new if m["incoming"] and not m["read"] and m["address"]
                 and time.time() - m["time"] < NOTIFY_WINDOW_S]
        by_key = {}
        for m in sorted(fresh, key=order_key):
            by_key.setdefault(conversation_key(m["address"]), []).append(m)
        for key, messages in by_key.items():
            waiting = {m["id"] for m in messages if m.get("partial")}
            if waiting:  # show the real text, emoji included, rather than the listing's
                if key not in self.held:
                    self.hold_timers[key] = GLib.timeout_add_seconds(FULL_TEXT_WAIT_S, self.hold_expired, key)
                self.held.setdefault(key, set()).update(waiting)
            elif key not in self.held:
                self.notify_conversation(key)

    def hold_expired(self, key):
        self.hold_timers.pop(key, None)
        self.release(key)
        return GLib.SOURCE_REMOVE

    def release(self, key):
        """Notify about a conversation whose new messages have their full text, or waited long enough."""
        if timer := self.hold_timers.pop(key, None):
            GLib.source_remove(timer)
        if self.held.pop(key, None) is not None:
            self.notify_conversation(key)

    def notify_conversation(self, key):
        if key in self.viewers.values():
            self.mark_read(key)
            return
        conversation = next((c for c in self.store.conversations() if c.key == key), None)
        if conversation and conversation.unread():
            n = Gio.Notification.new(conversation.title)
            n.set_body("\n".join(loose(body(m)) for m in conversation.unread()[-3:]))
            n.set_icon(Gio.ThemedIcon.new("chat-message-new-symbolic"))
            n.set_default_action_and_target("app.open", GLib.Variant("s", key))
            n.add_button_with_target("Reply", "app.open", GLib.Variant("s", key))
            n.add_button_with_target("Mark as Read", "app.mark-read", GLib.Variant("s", key))
            self.send_notification(f"conversation-{key}", n)

    def notify_failed(self, p):
        key = conversation_key(p["address"])
        if key in self.viewers.values():
            return
        title = next((c.title for c in self.store.conversations() if c.key == key), format_number(p["address"]))
        n = Gio.Notification.new(f"Not sent to {title}")
        n.set_body(loose(p["text"]))
        n.set_icon(Gio.ThemedIcon.new("dialog-warning-symbolic"))
        n.set_default_action_and_target("app.open", GLib.Variant("s", key))
        self.send_notification(f"failed-{key}", n)

    def mark_read(self, key):
        changed = False
        for m in self.store.messages.values():
            if m["incoming"] and not m["read"] and conversation_key(m["address"]) == key:
                m["read"] = changed = True
                self.map.mark_read(m["id"])
        self.withdraw_notification(f"conversation-{key}")
        if changed:
            self.store.save_soon()
            self.queue_changed()

    def queue_changed(self):
        if not self.changed_queued:
            self.changed_queued = True
            GLib.timeout_add(100, self.emit_changed)

    def emit_changed(self):
        self.changed_queued = False
        if self.bus:
            self.bus.emit_signal(None, OBJECT_PATH, INTERFACE, "Changed", None)
        return GLib.SOURCE_REMOVE


if __name__ == "__main__":
    GLib.set_application_name("Messages")
    sys.exit(Service().run(sys.argv))
