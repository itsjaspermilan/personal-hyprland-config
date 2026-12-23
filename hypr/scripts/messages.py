#!/usr/bin/env python3
"""Messages: the phone's SMS on the laptop, read and sent over Bluetooth (bt_map.py does the talking).

Runs in the background from login (--background) so new texts pop up as notifications; starting it again,
or clicking a notification, opens the window. Closing the window only hides it. Messages are kept in
~/.local/share/dev.jasper.messages/messages.json (readable only by the user), so the history is there while the
phone is away; sending needs the phone in range.

Needs python-gobject, gtk4, libadwaita and bluez (obexd), and the phone paired with "Text messages" allowed.
"""
import json
import os
import re
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

import bt_map  # noqa: E402

APP_ID = "dev.jasper.messages"
STORE = Path(GLib.get_user_data_dir()) / APP_ID / "messages.json"
NOTIFY_WINDOW_S = 24 * 3600  # only notify about messages younger than this
SEND_TIMEOUT_S = 120  # a sent message that never shows up in the phone's sent folder is marked as failed

CSS = """
.bubble { border-radius: 16px; padding: 7px 12px; }
.bubble.in { background: alpha(currentColor, 0.08); }
.bubble.out { background: var(--accent-bg-color); color: var(--accent-fg-color); }
.bubble.out.pending { opacity: 0.6; }
.bubble.out.failed { background: var(--error-bg-color); color: var(--error-fg-color); }
.meta { font-size: 0.8em; opacity: 0.55; margin: 0 6px 6px 6px; }
.day { font-size: 0.85em; font-weight: bold; opacity: 0.55; margin: 12px 0 6px 0; }
.thread { padding: 12px 18px; }
.composer { padding: 6px 12px 12px 12px; }
.conversation .name { font-weight: bold; }
.conversation.unread .snippet { opacity: 1; font-weight: bold; }
.conversation .snippet, .conversation .when { opacity: 0.6; }
.conversation .when { font-size: 0.85em; }
.unread-dot { background: var(--accent-bg-color); border-radius: 4px; min-width: 8px; min-height: 8px; }
"""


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


class Conversation:
    def __init__(self, key):
        self.key = key
        self.messages = []
        self.address = ""
        self.name = ""

    @property
    def title(self):
        return self.name or format_number(self.address)

    @property
    def last(self):
        return self.messages[-1] if self.messages else None

    def unread(self):
        return [m for m in self.messages if m["incoming"] and not m["read"]]


class Store:
    """Every message seen, by its MAP handle, plus messages being sent (not saved)."""

    def __init__(self):
        self.messages = {}
        self.pending = []
        self.save_timer = 0
        try:
            self.messages = {m["id"]: m for m in json.loads(STORE.read_text())["messages"]}
        except (OSError, ValueError, KeyError):
            pass

    def save_soon(self):
        if not self.save_timer:
            self.save_timer = GLib.timeout_add_seconds(2, self.save)

    def save(self):
        self.save_timer = 0
        STORE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = STORE.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump({"messages": list(self.messages.values())}, f)
        tmp.replace(STORE)
        return GLib.SOURCE_REMOVE

    @property
    def newest(self):
        return max((m["time"] for m in self.messages.values()), default=None)

    def merge(self, found):
        """Add or update listed messages; returns the ones not seen before."""
        new = []
        for m in found:
            old = self.messages.get(m["id"])
            if old:
                old["read"] = old["read"] or m["read"]
                old["name"] = m["name"] or old["name"]
                continue
            self.messages[m["id"]] = m
            new.append(m)
            if not m["incoming"]:  # the phone has sent a message we queued
                for p in self.pending:
                    # The listed text can differ slightly (emoji, line breaks), so a sent message in the same
                    # conversation from after we queued one counts too; the clocks may be a minute apart.
                    if conversation_key(p["address"]) == conversation_key(m["address"]) \
                            and (loose(p["text"]) == loose(m["text"]) or m["time"] >= p["time"] - 60):
                        self.pending.remove(p)
                        break
        if found:
            self.save_soon()
        return new

    def conversations(self):
        by_key = {}
        for m in sorted(list(self.messages.values()) + self.pending, key=lambda m: m["time"]):
            if not m["address"]:
                continue
            c = by_key.setdefault(conversation_key(m["address"]), Conversation(conversation_key(m["address"])))
            c.messages.append(m)
            c.address = m["address"]
            if m["name"] and conversation_key(m["name"]) != c.key:
                c.name = m["name"]
        return sorted(by_key.values(), key=lambda c: c.last["time"], reverse=True)


class ConversationRow(Gtk.ListBoxRow):
    def __init__(self, conversation):
        super().__init__()
        self.key = conversation.key
        self.add_css_class("conversation")
        unread = bool(conversation.unread())
        if unread:
            self.add_css_class("unread")
        grid = Gtk.Grid(column_spacing=8, row_spacing=2, margin_top=8, margin_bottom=8, margin_start=6,
                        margin_end=6)
        name = Gtk.Label(label=conversation.title, xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END)
        name.add_css_class("name")
        when = Gtk.Label(label=short_time(conversation.last["time"]), xalign=1)
        when.add_css_class("when")
        last = conversation.last
        text = loose(last["text"]) or ("Picture message" if last.get("mms") else "")
        snippet = Gtk.Label(label=("You: " if not last["incoming"] else "") + text, xalign=0, hexpand=True,
                            ellipsize=Pango.EllipsizeMode.END, single_line_mode=True)
        snippet.add_css_class("snippet")
        dot = Gtk.Box(valign=Gtk.Align.CENTER, halign=Gtk.Align.END, visible=unread)
        dot.add_css_class("unread-dot")
        grid.attach(name, 0, 0, 1, 1)
        grid.attach(when, 1, 0, 1, 1)
        grid.attach(snippet, 0, 1, 1, 1)
        grid.attach(dot, 1, 1, 1, 1)
        self.set_child(grid)


class Window(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Messages", default_width=960, default_height=680,
                         hide_on_close=True)
        self.app = app
        self.current = None  # key of the open conversation
        self.shown = None  # (key, number of messages) last drawn, to keep the scroll position on redraws
        self.draft_address = None  # number typed into "New message" that has no conversation yet

        # Sidebar: conversations
        self.status = Adw.WindowTitle(title="Messages")
        side_header = Adw.HeaderBar(title_widget=self.status)
        new_button = Gtk.Button(icon_name="document-edit-symbolic", tooltip_text="New message (Ctrl+N)")
        new_button.connect("clicked", lambda _b: self.ask_number())
        side_header.pack_start(new_button)
        self.banner = Adw.Banner()
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.list.add_css_class("navigation-sidebar")
        self.list.connect("row-activated", lambda _l, row: self.open(row.key))
        self.list_stack = Gtk.Stack()
        self.list_stack.add_named(Gtk.ScrolledWindow(child=self.list, vexpand=True,
                                                     hscrollbar_policy=Gtk.PolicyType.NEVER), "list")
        self.list_stack.add_named(Adw.StatusPage(icon_name="chat-message-new-symbolic", title="No Messages",
                                                 description="Texts from your phone show up here"), "empty")
        side = Adw.ToolbarView(content=self.list_stack)
        side.add_top_bar(side_header)
        side.add_top_bar(self.banner)

        # Content: one conversation
        self.thread_title = Adw.WindowTitle()
        content_header = Adw.HeaderBar(title_widget=self.thread_title)
        self.thread = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.thread.add_css_class("thread")
        self.scroller = Gtk.ScrolledWindow(child=Adw.Clamp(child=self.thread, maximum_size=760), vexpand=True,
                                           hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.entry = Gtk.Entry(placeholder_text="Text message", hexpand=True)
        self.entry.connect("activate", lambda _e: self.send())
        self.entry.connect("changed", lambda _e: self.update_send())
        self.send_button = Gtk.Button(icon_name="go-up-symbolic", tooltip_text="Send", valign=Gtk.Align.CENTER)
        self.send_button.add_css_class("suggested-action")
        self.send_button.add_css_class("circular")
        self.send_button.connect("clicked", lambda _b: self.send())
        composer = Gtk.Box(spacing=8)
        composer.add_css_class("composer")
        composer.append(self.entry)
        composer.append(self.send_button)
        thread_view = Adw.ToolbarView(content=self.scroller)
        thread_view.add_top_bar(content_header)
        thread_view.add_bottom_bar(Adw.Clamp(child=composer, maximum_size=760))
        nothing = Adw.ToolbarView(content=Adw.StatusPage(icon_name="chat-message-new-symbolic",
                                                         title="No Conversation Selected"))
        nothing.add_top_bar(Adw.HeaderBar(show_title=False))
        self.content_stack = Gtk.Stack()
        self.content_stack.add_named(nothing, "none")
        self.content_stack.add_named(thread_view, "thread")

        self.split = Adw.NavigationSplitView(
            sidebar=Adw.NavigationPage(child=side, title="Messages"),
            content=Adw.NavigationPage(child=self.content_stack, title="Conversation"))
        self.set_content(self.split)
        breakpoint = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 600sp"))
        breakpoint.add_setter(self.split, "collapsed", True)
        self.add_breakpoint(breakpoint)

        keys = Gtk.ShortcutController()
        keys.add_shortcut(Gtk.Shortcut.new(Gtk.ShortcutTrigger.parse_string("<Control>n"),
                                           Gtk.CallbackAction.new(lambda *_: self.ask_number() or True)))
        keys.add_shortcut(Gtk.Shortcut.new(Gtk.ShortcutTrigger.parse_string("<Control>w"),
                                           Gtk.CallbackAction.new(lambda *_: self.close() or True)))
        self.add_controller(keys)
        self.connect("notify::is-active", lambda *_: self.mark_read())
        self.update_status()
        self.refresh()

    # Updating

    def update_status(self):
        map_ = self.app.map
        phone = map_.phone[2] if map_.phone else "Phone"
        subtitle, banner = {
            bt_map.CONNECTED: (phone, None),
            bt_map.CONNECTING: (f"Connecting to {phone}…", None),
            bt_map.DISCONNECTED: (f"{phone} not connected", f"{phone} is out of range or Bluetooth is off"),
            bt_map.UNPAIRED: ("No phone", "Pair your phone in Bluetooth settings and allow Text messages"),
        }[map_.state]
        self.status.set_subtitle(subtitle)
        self.banner.set_title(banner or "")
        self.banner.set_revealed(banner is not None)
        self.update_send()

    def update_send(self):
        connected = self.app.map.state == bt_map.CONNECTED
        self.send_button.set_sensitive(connected and bool(self.entry.get_text().strip()))
        self.send_button.set_tooltip_text("Send" if connected else "Phone not connected")

    def refresh(self):
        conversations = self.app.store.conversations()
        while row := self.list.get_row_at_index(0):
            self.list.remove(row)
        for c in conversations:
            row = ConversationRow(c)
            self.list.append(row)
            if c.key == self.current:
                self.list.select_row(row)
        self.list_stack.set_visible_child_name("list" if conversations else "empty")
        if self.current:
            self.show_thread(next((c for c in conversations if c.key == self.current), None))

    def open(self, key, address=None):
        self.current = key
        self.draft_address = address
        self.entry.set_text("")
        self.refresh()
        self.split.set_show_content(True)
        self.entry.grab_focus()
        self.mark_read()

    def show_thread(self, conversation):
        if conversation is None and not self.draft_address:
            self.current = None
            self.content_stack.set_visible_child_name("none")
            return
        if conversation:
            self.draft_address = None
        self.content_stack.set_visible_child_name("thread")
        address = conversation.address if conversation else self.draft_address
        title = conversation.title if conversation else format_number(address)
        self.thread_title.set_title(title)
        self.thread_title.set_subtitle(format_number(address) if title != format_number(address) else "")
        self.split.get_content().set_title(title)

        while child := self.thread.get_first_child():
            self.thread.remove(child)
        messages = conversation.messages if conversation else []
        for i, m in enumerate(messages):
            day = date.fromtimestamp(m["time"])
            if i == 0 or day != date.fromtimestamp(messages[i - 1]["time"]):
                label = Gtk.Label(label=day_title(day))
                label.add_css_class("day")
                self.thread.append(label)
            self.thread.append(self.bubble(m))
            following = messages[i + 1] if i + 1 < len(messages) else None
            status = m.get("status")
            if status or not following or following["incoming"] != m["incoming"] \
                    or following["time"] - m["time"] > 600:
                text = {"sending": "Sending…", "failed": "Not sent"}.get(status) \
                    or datetime.fromtimestamp(m["time"]).strftime("%H:%M")
                meta = Gtk.Label(label=text, halign=Gtk.Align.START if m["incoming"] else Gtk.Align.END)
                meta.add_css_class("meta")
                self.thread.append(meta)
        shown, self.shown = self.shown, (self.current, len(messages))
        if shown != self.shown:  # another conversation or a new message
            GLib.idle_add(self.scroll_to_end)
        else:
            value = self.scroller.get_vadjustment().get_value()
            GLib.idle_add(lambda: self.scroller.get_vadjustment().set_value(value) and GLib.SOURCE_REMOVE)

    def bubble(self, m):
        text = m["text"] or ("Picture message — open it on your phone" if m.get("mms") else "")
        label = Gtk.Label(label=text, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, xalign=0, selectable=True,
                          max_width_chars=48, halign=Gtk.Align.START if m["incoming"] else Gtk.Align.END)
        label.add_css_class("bubble")
        label.add_css_class("in" if m["incoming"] else "out")
        if m.get("status"):
            label.add_css_class(m["status"])
        label.set_margin_bottom(2)
        if m["incoming"]:
            label.set_margin_end(80)
        else:
            label.set_margin_start(80)
        return label

    def scroll_to_end(self):
        adjustment = self.scroller.get_vadjustment()
        adjustment.set_value(adjustment.get_upper())
        return GLib.SOURCE_REMOVE

    def mark_read(self):
        if self.is_active() and self.current and self.get_visible():
            self.app.mark_read(self.current)

    # Sending

    def send(self):
        text = self.entry.get_text().strip()
        if not text or not self.current or self.app.map.state != bt_map.CONNECTED:
            return
        conversation = next((c for c in self.app.store.conversations() if c.key == self.current), None)
        address = conversation.address if conversation else self.draft_address
        self.entry.set_text("")
        self.app.send(address, text)

    def ask_number(self):
        entry = Gtk.Entry(placeholder_text="Phone number", input_purpose=Gtk.InputPurpose.PHONE,
                          activates_default=True)
        dialog = Adw.AlertDialog(heading="New Message", extra_child=entry, default_response="open",
                                 close_response="cancel")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("open", "Open")
        dialog.set_response_appearance("open", Adw.ResponseAppearance.SUGGESTED)

        def chosen(_dialog, response):
            number = re.sub(r"[^\d+]", "", entry.get_text())
            if response == "open" and re.sub(r"\D", "", number):
                self.open(conversation_key(number), number)
        dialog.connect("response", chosen)
        dialog.present(self)
        entry.grab_focus()


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.add_main_option("background", 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE,
                             "Start without a window (for login)", None)
        self.background = False
        self.window = None
        self.store = None
        self.map = None
        self.requested = set()  # messages whose full text is being fetched
        self.refresh_queued = False
        self.next_pending = 1

    def do_handle_local_options(self, options):
        self.background = options.contains("background")
        self.register(None)
        if self.get_is_remote() and self.background:
            return 0  # already running
        return -1

    def do_startup(self):
        Adw.Application.do_startup(self)
        self.hold()
        css = Gtk.CssProvider()
        css.load_from_string(CSS)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        for name, callback in (("open", self.on_open), ("mark-read", lambda _a, key: self.mark_read(
                key.get_string()))):
            action = Gio.SimpleAction.new(name, GLib.VariantType("s"))
            action.connect("activate", callback)
            self.add_action(action)
        quit_action = Gio.SimpleAction.new("quit", None)
        quit_action.connect("activate", lambda *_: self.quit())
        self.add_action(quit_action)
        self.set_accels_for_action("app.quit", ["<Control>q"])

        self.store = Store()
        self.map = bt_map.MapClient()
        self.map.connect("state-changed", self.on_state)
        self.map.connect("messages", self.on_messages)
        self.map.start(self.store.newest)

    def do_activate(self):
        if self.background:
            self.background = False
            return
        self.show_window()

    def show_window(self):
        if not self.window:
            self.window = Window(self)
        self.window.present()
        self.window.mark_read()

    def on_open(self, _action, key):
        self.show_window()
        self.window.open(key.get_string())

    # From the phone

    def on_state(self, map_):
        if map_.state == bt_map.CONNECTED:
            self.requested.clear()  # fetches queued in a lost session were dropped
        if self.window:
            self.window.update_status()

    def on_messages(self, _map, found, first):
        # Read here while the phone was away: tell it now that it lists them
        for m in found:
            if m["incoming"] and not m["read"] and self.store.messages.get(m["id"], {}).get("read"):
                self.map.mark_read(m["id"])
        new = self.store.merge(found)
        for m in sorted(self.store.messages.values(), key=lambda m: m["time"], reverse=True):
            if m.get("partial") and m["id"] not in self.requested:
                self.requested.add(m["id"])
                self.map.fetch(m["id"], lambda text, m=m: self.on_full_text(m, text))
        if not first:
            self.notify_new(new)
        self.queue_refresh()

    def on_full_text(self, m, text):
        if text is not None:
            m["text"], m["partial"] = text, False
            self.store.save_soon()
            self.queue_refresh()

    def notify_new(self, new):
        fresh = [m for m in new if m["incoming"] and not m["read"] and m["address"]
                 and time.time() - m["time"] < NOTIFY_WINDOW_S]
        by_key = {}
        for m in sorted(fresh, key=lambda m: m["time"]):
            by_key.setdefault(conversation_key(m["address"]), []).append(m)
        for key, messages in by_key.items():
            if self.window and self.window.is_active() and self.window.current == key:
                self.mark_read(key)
                continue
            conversation = next(c for c in self.store.conversations() if c.key == key)
            unread = conversation.unread()
            body = "\n".join(loose(m["text"]) or "Picture message" for m in unread[-3:])
            n = Gio.Notification.new(conversation.title)
            n.set_body(body)
            n.set_icon(Gio.ThemedIcon.new("chat-message-new-symbolic"))
            n.set_default_action_and_target("app.open", GLib.Variant("s", key))
            n.add_button_with_target("Reply", "app.open", GLib.Variant("s", key))
            n.add_button_with_target("Mark as Read", "app.mark-read", GLib.Variant("s", key))
            self.send_notification(f"conversation-{key}", n)

    def mark_read(self, key):
        changed = False
        for m in self.store.messages.values():
            if m["incoming"] and not m["read"] and conversation_key(m["address"]) == key:
                m["read"] = changed = True
                self.map.mark_read(m["id"])
        self.withdraw_notification(f"conversation-{key}")
        if changed:
            self.store.save_soon()
            self.queue_refresh()

    # To the phone

    def send(self, address, text):
        pending = {"id": f"pending-{self.next_pending}", "incoming": False, "address": address, "name": "",
                   "time": time.time(), "text": text, "read": True, "status": "sending"}
        self.next_pending += 1
        self.store.pending.append(pending)

        def failed():
            if pending in self.store.pending:
                pending["status"] = "failed"
                self.queue_refresh()
            return GLib.SOURCE_REMOVE

        def handed_over(ok):
            if not ok:
                failed()
            else:  # the phone reports the sent message, which syncs and replaces this one
                GLib.timeout_add_seconds(SEND_TIMEOUT_S, failed)
        self.map.send(address, text, handed_over)
        self.queue_refresh()

    def queue_refresh(self):
        if not self.refresh_queued:
            self.refresh_queued = True
            GLib.timeout_add(100, self.do_refresh)

    def do_refresh(self):
        self.refresh_queued = False
        if self.window:
            self.window.refresh()
            self.window.mark_read()
        return GLib.SOURCE_REMOVE


if __name__ == "__main__":
    GLib.set_application_name("Messages")
    sys.exit(App().run(sys.argv))
