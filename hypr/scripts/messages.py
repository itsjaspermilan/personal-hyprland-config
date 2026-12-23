#!/usr/bin/env python3
"""Messages: the phone's SMS on the laptop, in a window. The Messages service (messages_service.py) talks to the
phone, keeps the history and sends notifications; this is one front end for it, the terminal version
(messages_tui.py) another. messages.py --open <conversation> opens the window on that conversation.

Needs python-gobject, gtk4 and libadwaita.
"""
import json
import sys
from datetime import date, datetime
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

import emoji_codes  # noqa: E402
from messages_core import (APP_ID, Client, body, clean_number, conversation_key, day_title,  # noqa: E402
                           format_number, group, loose, short_time, show_time, status_label, write_private)

WINDOW_STATE = Path(GLib.get_user_cache_dir()) / APP_ID / "window.json"
SIDEBAR_WIDTH = 320

CSS = """
.bubble { border-radius: 16px; padding: 7px 12px; }
.bubble.in { background: alpha(currentColor, 0.1); }
.bubble.out { background: var(--accent-bg-color); color: var(--accent-fg-color); }
.bubble.out.queued, .bubble.out.sending { opacity: 0.6; }
.bubble.out.failed { background: var(--error-bg-color); color: var(--error-fg-color); }
.meta { font-size: 0.8em; opacity: 0.55; margin: 0 6px 6px 6px; }
.meta-actions { margin: 0 0 6px 0; }
.meta-actions .meta { margin: 0 6px; }
.meta-actions button { font-size: 0.8em; min-height: 20px; padding: 0 8px; }
.day { font-size: 0.85em; font-weight: bold; opacity: 0.55; margin: 12px 0 6px 0; }
.thread { padding: 12px 18px; }
.composer { padding: 6px 12px 12px 12px; }
.conversation .name { font-weight: bold; }
.conversation.unread .snippet { opacity: 1; font-weight: bold; }
.conversation .snippet, .conversation .when { opacity: 0.6; }
.conversation .when { font-size: 0.85em; }
.conversation .pin { opacity: 0.6; }
.unread-dot { background: var(--accent-bg-color); border-radius: 4px; min-width: 8px; min-height: 8px; }
.emoji-row { padding: 4px 8px; }
.emoji-row .emoji { font-size: 1.3em; }
.emoji-row .code { opacity: 0.7; }

/* See-through like Firefox: Hyprland blurs what is behind, more opaque when the window isn't focused */
window.messages {
  --window-bg-color: rgba(250, 250, 251, 0.6);
  --view-bg-color: transparent;
  --headerbar-bg-color: transparent;
  --headerbar-backdrop-color: transparent;
  --headerbar-shade-color: rgba(0, 0, 0, 0.06);
}
window.messages:backdrop { --window-bg-color: rgba(250, 250, 251, 0.78); }
window.messages .side { background: rgba(255, 255, 255, 0.3); }
@media (prefers-color-scheme: dark) {
  window.messages { --window-bg-color: rgba(34, 34, 38, 0.62); --headerbar-shade-color: rgba(0, 0, 0, 0.2); }
  window.messages:backdrop { --window-bg-color: rgba(34, 34, 38, 0.82); }
  window.messages .side { background: rgba(0, 0, 0, 0.14); }
}
"""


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
        last = conversation.last
        when = Gtk.Label(label=short_time(last["time"]), xalign=1)
        when.add_css_class("when")
        top = Gtk.Box(spacing=4, halign=Gtk.Align.END)
        if conversation.pinned:
            pin = Gtk.Image(icon_name="view-pin-symbolic", pixel_size=12, tooltip_text="Pinned")
            pin.add_css_class("pin")
            top.append(pin)
        top.append(when)
        prefix = "" if last["incoming"] else ("Not sent: " if last.get("status") == "failed" else "You: ")
        snippet = Gtk.Label(label=prefix + loose(body(last)), xalign=0, hexpand=True,
                            ellipsize=Pango.EllipsizeMode.END, single_line_mode=True)
        snippet.add_css_class("snippet")
        dot = Gtk.Box(valign=Gtk.Align.CENTER, halign=Gtk.Align.END, visible=unread)
        dot.add_css_class("unread-dot")
        grid.attach(name, 0, 0, 1, 1)
        grid.attach(top, 1, 0, 1, 1)
        grid.attach(snippet, 0, 1, 1, 1)
        grid.attach(dot, 1, 1, 1, 1)
        self.set_child(grid)


class EmojiRow(Gtk.ListBoxRow):
    def __init__(self, code, emoji):
        super().__init__()
        self.emoji = emoji
        self.add_css_class("emoji-row")
        box = Gtk.Box(spacing=10, margin_start=4, margin_end=4)
        glyph = Gtk.Label(label=emoji)
        glyph.add_css_class("emoji")
        name = Gtk.Label(label=f":{code}:", xalign=0, ellipsize=Pango.EllipsizeMode.END)
        name.add_css_class("code")
        box.append(glyph)
        box.append(name)
        self.set_child(box)


class Composer(Gtk.Box):
    """The text field and send button. :code: turns into its emoji as the second colon is typed, and from
    two letters on a list of matches opens above (Up/Down to choose, Tab or Enter to take, Esc to close)."""

    def __init__(self, send):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.add_css_class("composer")
        self.on_send = send
        self.dismissed = None  # the code Esc closed the list for
        self.entry = Gtk.Entry(placeholder_text="Text message  (:emoji: works)", hexpand=True)
        self.entry.connect("activate", lambda _e: self.send())
        self.entry.connect("changed", lambda _e: self.changed())
        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self.on_key)
        self.entry.add_controller(keys)
        self.button = Gtk.Button(icon_name="go-up-symbolic", tooltip_text="Send", valign=Gtk.Align.CENTER)
        self.button.add_css_class("suggested-action")
        self.button.add_css_class("circular")
        self.button.connect("clicked", lambda _b: self.send())
        self.button.set_sensitive(False)

        self.matches = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE, can_focus=False)
        self.matches.add_css_class("boxed-list")
        self.matches.connect("row-activated", lambda _l, row: self.pick(row.emoji))
        self.revealer = Gtk.Revealer(child=self.matches, transition_type=Gtk.RevealerTransitionType.SLIDE_UP,
                                     transition_duration=120, margin_bottom=6)
        row = Gtk.Box(spacing=8)
        row.append(self.entry)
        row.append(self.button)
        self.append(self.revealer)
        self.append(row)

    def text(self):
        return self.entry.get_text()

    def clear(self):
        self.entry.set_text("")

    def send(self):
        if self.revealer.get_reveal_child() and (row := self.matches.get_selected_row()):
            self.pick(row.emoji)
            return
        text = emoji_codes.replace_codes(self.entry.get_text().strip())
        if text and self.on_send(text):
            self.clear()

    def changed(self):
        self.button.set_sensitive(bool(self.entry.get_text().strip()))
        GLib.idle_add(self.update_matches)  # the cursor moves after "changed"

    def before_cursor(self):
        return self.entry.get_text()[:self.entry.get_position()]

    def update_matches(self):
        before = self.before_cursor()
        if done := emoji_codes.finished(before):
            self.replace(done[0], done[1])
            return GLib.SOURCE_REMOVE
        query = emoji_codes.typing(before)
        found = emoji_codes.complete(query) if query and query != self.dismissed else []
        if query != self.dismissed:
            self.dismissed = None
        while row := self.matches.get_row_at_index(0):
            self.matches.remove(row)
        for code, emoji in found:
            self.matches.append(EmojiRow(code, emoji))
        if found:
            self.matches.select_row(self.matches.get_row_at_index(0))
        self.revealer.set_reveal_child(bool(found))
        return GLib.SOURCE_REMOVE

    def replace(self, start, emoji):
        """Put emoji in place of the :code being typed (from start up to the cursor)."""
        end = self.entry.get_position()
        self.entry.delete_text(start, end)
        self.entry.insert_text(emoji, start)
        self.entry.set_position(start + len(emoji))
        self.revealer.set_reveal_child(False)

    def pick(self, emoji):
        before = self.before_cursor()
        self.replace(len(before) - len(emoji_codes.typing(before) or "") - 1, emoji)

    def on_key(self, _controller, keyval, _code, _state):
        if not self.revealer.get_reveal_child():
            return False
        row = self.matches.get_selected_row()
        index = row.get_index() if row else -1
        if keyval in (Gdk.KEY_Up, Gdk.KEY_Down):
            step = -1 if keyval == Gdk.KEY_Up else 1
            if target := self.matches.get_row_at_index(index + step):
                self.matches.select_row(target)
            return True
        if keyval in (Gdk.KEY_Tab, Gdk.KEY_Return, Gdk.KEY_KP_Enter) and row:
            self.pick(row.emoji)
            return True
        if keyval == Gdk.KEY_Escape:
            self.dismissed = emoji_codes.typing(self.before_cursor())
            self.revealer.set_reveal_child(False)
            return True
        return False


class Window(Adw.ApplicationWindow):
    """Conversations on the left (drag the divider to resize; it is remembered), the open one on the right.
    Narrower than 600sp, only one of the two shows at a time."""

    def __init__(self, app):
        super().__init__(application=app, title="Messages", default_width=960, default_height=680)
        self.add_css_class("messages")
        self.app = app
        self.current = None  # key of the open conversation
        self.shown = None  # (key, number of messages) last drawn, to keep the scroll position on redraws
        self.draft_address = None  # number typed into "New message" that has no conversation yet
        self.narrow = False
        self.save_timer = 0

        # Sidebar: conversations
        self.status = Adw.WindowTitle(title="Messages")
        self.side_header = Adw.HeaderBar(title_widget=self.status, show_end_title_buttons=False)
        new_button = Gtk.Button(icon_name="document-edit-symbolic", tooltip_text="New message (Ctrl+N)")
        new_button.connect("clicked", lambda _b: self.ask_number())
        self.side_header.pack_start(new_button)
        self.banner = Adw.Banner()
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.list.add_css_class("navigation-sidebar")
        self.list.connect("row-activated", lambda _l, row: self.open(row.key))
        self.list_stack = Gtk.Stack()
        self.list_stack.add_named(Gtk.ScrolledWindow(child=self.list, vexpand=True,
                                                     hscrollbar_policy=Gtk.PolicyType.NEVER), "list")
        self.list_stack.add_named(Adw.StatusPage(icon_name="chat-message-new-symbolic", title="No Messages",
                                                 description="Texts from your phone show up here"), "empty")
        self.side = Adw.ToolbarView(content=self.list_stack, width_request=220)
        self.side.add_css_class("side")
        self.side.add_top_bar(self.side_header)
        self.side.add_top_bar(self.banner)

        # Content: one conversation
        self.thread_title = Adw.WindowTitle()
        self.content_header = Adw.HeaderBar(title_widget=self.thread_title, show_start_title_buttons=False)
        self.back_button = Gtk.Button(icon_name="go-previous-symbolic", tooltip_text="Back", visible=False)
        self.back_button.connect("clicked", lambda _b: self.close_thread())
        self.content_header.pack_start(self.back_button)
        self.thread = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.thread.add_css_class("thread")
        self.scroller = Gtk.ScrolledWindow(child=Adw.Clamp(child=self.thread, maximum_size=760), vexpand=True,
                                           hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.composer = Composer(self.send)
        thread_view = Adw.ToolbarView(content=self.scroller)
        thread_view.add_top_bar(self.content_header)
        thread_view.add_bottom_bar(Adw.Clamp(child=self.composer, maximum_size=760))
        self.nothing_header = Adw.HeaderBar(show_title=False, show_start_title_buttons=False)
        nothing = Adw.ToolbarView(content=Adw.StatusPage(icon_name="chat-message-new-symbolic",
                                                         title="No Conversation Selected"))
        nothing.add_top_bar(self.nothing_header)
        self.content_stack = Gtk.Stack(width_request=300)
        self.content_stack.add_named(nothing, "none")
        self.content_stack.add_named(thread_view, "thread")

        self.paned = Gtk.Paned(start_child=self.side, end_child=self.content_stack, resize_start_child=False,
                               shrink_start_child=False, shrink_end_child=False,
                               position=self.load_state().get("sidebar", SIDEBAR_WIDTH))
        self.paned.connect("notify::position", lambda *_: self.save_state_soon())
        self.set_content(self.paned)
        breakpoint = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 600sp"))
        breakpoint.connect("apply", lambda _b: self.set_narrow(True))
        breakpoint.connect("unapply", lambda _b: self.set_narrow(False))
        self.add_breakpoint(breakpoint)

        keys = Gtk.ShortcutController()
        keys.add_shortcut(Gtk.Shortcut.new(Gtk.ShortcutTrigger.parse_string("<Control>n"),
                                           Gtk.CallbackAction.new(lambda *_: self.ask_number() or True)))
        keys.add_shortcut(Gtk.Shortcut.new(Gtk.ShortcutTrigger.parse_string("<Control>w"),
                                           Gtk.CallbackAction.new(lambda *_: self.close() or True)))
        self.add_controller(keys)
        pin = Gio.SimpleAction.new("pin", GLib.VariantType("s"))
        pin.connect("activate", lambda _a, key: self.toggle_pin(key.get_string()))
        self.add_action(pin)
        # Right-click or long-press a conversation for its menu
        click = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
        click.connect("pressed", lambda _g, _n, x, y: self.row_menu(self.list.get_row_at_y(int(y)), x, y))
        hold = Gtk.GestureLongPress()
        hold.connect("pressed", lambda _g, x, y: self.row_menu(self.list.get_row_at_y(int(y)), x, y))
        menu_key = Gtk.ShortcutController()
        focused_row = lambda: self.list.get_focus_child() or self.list.get_selected_row()  # noqa: E731
        menu_key.add_shortcut(Gtk.Shortcut.new(Gtk.ShortcutTrigger.parse_string("Menu|<Shift>F10"),
                                               Gtk.CallbackAction.new(lambda *_: self.row_menu(focused_row()))))
        for controller in (click, hold, menu_key):
            self.list.add_controller(controller)
        self.connect("notify::is-active", lambda *_: self.mark_read())
        self.banner.connect("button-clicked", lambda _b: self.app.start_service())
        self.update_status()
        self.refresh()
        self.layout()

    # Layout

    def load_state(self):
        try:
            return json.loads(WINDOW_STATE.read_text())
        except (OSError, ValueError):
            return {}

    def save_state_soon(self):
        if not self.narrow and not self.save_timer:
            self.save_timer = GLib.timeout_add(500, self.save_state)

    def save_state(self):
        self.save_timer = 0
        write_private(WINDOW_STATE, {"sidebar": self.paned.get_position()})
        return GLib.SOURCE_REMOVE

    def set_narrow(self, narrow):
        self.narrow = narrow
        self.layout()

    def layout(self):
        """Wide: both panes. Narrow: the list, or the open conversation with a back button."""
        open_ = self.current is not None
        self.side.set_visible(not self.narrow or not open_)
        self.content_stack.set_visible(not self.narrow or open_)
        self.back_button.set_visible(self.narrow)
        self.side_header.set_show_end_title_buttons(self.narrow)
        self.content_header.set_show_start_title_buttons(self.narrow)

    def close_thread(self):
        self.current = self.draft_address = None
        self.list.unselect_all()
        self.refresh()
        self.layout()
        self.mark_read()

    # Pinning

    def row_menu(self, row, x=None, y=None):
        if row is None:
            return False
        conversation = next((c for c in self.app.conversations if c.key == row.key), None)
        if conversation is None:
            return False
        menu = Gio.Menu()
        item = Gio.MenuItem.new("Unpin" if conversation.pinned else "Pin to Top", None)
        item.set_action_and_target_value("win.pin", GLib.Variant("s", row.key))
        menu.append_item(item)
        popover = Gtk.PopoverMenu.new_from_model(menu)
        popover.set_parent(row)
        popover.set_has_arrow(False)
        if x is not None:
            _ok, rx, ry = self.list.translate_coordinates(row, x, y)
            rect = Gdk.Rectangle()
            rect.x, rect.y, rect.width, rect.height = int(rx), int(ry), 1, 1
            popover.set_pointing_to(rect)
        popover.connect("closed", lambda p: GLib.idle_add(p.unparent))
        popover.popup()
        return True

    def toggle_pin(self, key):
        conversation = next((c for c in self.app.conversations if c.key == key), None)
        if conversation:
            self.app.call("Pin", "(sb)", key, not conversation.pinned)

    # Updating

    def update_status(self):
        state = self.app.data["state"]
        phone = self.app.data.get("phone") or "Phone"
        subtitle, banner = {
            "connected": (phone, None),
            "connecting": (f"Connecting to {phone}…", None),
            "unpaired": ("No phone", "Pair your phone in Bluetooth settings and allow Text messages"),
            "gone": ("Not running", "The Messages service isn't running"),
        }.get(state, (f"{phone} not connected", f"{phone} is out of range or Bluetooth is off"))
        self.status.set_subtitle(subtitle)
        self.banner.set_title(banner or "")
        self.banner.set_button_label("Start" if state == "gone" else None)
        self.banner.set_revealed(banner is not None)
        connected = state == "connected"
        self.composer.button.set_tooltip_text("Send" if connected else "Send when the phone is back")

    def refresh(self):
        conversations = self.app.conversations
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
        else:
            self.content_stack.set_visible_child_name("none")

    def open(self, key, address=None):
        self.current = key
        self.draft_address = address
        self.composer.clear()
        self.refresh()
        self.layout()
        self.composer.entry.grab_focus()
        self.mark_read()

    def show_thread(self, conversation):
        if conversation is None and not self.draft_address:
            self.current = None
            self.content_stack.set_visible_child_name("none")
            self.layout()
            return
        if conversation:
            self.draft_address = None
        self.content_stack.set_visible_child_name("thread")
        address = conversation.address if conversation else self.draft_address
        title = conversation.title if conversation else format_number(address)
        self.thread_title.set_title(title)
        self.thread_title.set_subtitle(format_number(address) if title != format_number(address) else "")

        while child := self.thread.get_first_child():
            self.thread.remove(child)
        messages = conversation.messages if conversation else []
        delivered = conversation.last_delivered() if conversation else None
        connected = self.app.data["state"] == "connected"
        for i, m in enumerate(messages):
            day = date.fromtimestamp(m["time"])
            if i == 0 or day != date.fromtimestamp(messages[i - 1]["time"]):
                label = Gtk.Label(label=day_title(day))
                label.add_css_class("day")
                self.thread.append(label)
            self.thread.append(self.bubble(m))
            following = messages[i + 1] if i + 1 < len(messages) else None
            status = status_label(m, connected)
            if status or m is delivered or show_time(m, following):
                clock = datetime.fromtimestamp(m["time"]).strftime("%H:%M")
                text = status or (f"Delivered · {clock}" if m is delivered else clock)
                self.thread.append(self.meta(m, text))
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

    def meta(self, m, text):
        label = Gtk.Label(label=text, halign=Gtk.Align.START if m["incoming"] else Gtk.Align.END)
        label.add_css_class("meta")
        if m.get("status") not in ("queued", "failed"):
            return label
        label.set_valign(Gtk.Align.CENTER)
        box = Gtk.Box(spacing=2, halign=Gtk.Align.END)
        box.add_css_class("meta-actions")
        actions = (("Retry", lambda mid: self.app.call("Retry", "(s)", mid)),
                   ("Delete", lambda mid: self.app.call("Delete", "(s)", mid)))
        for name, action in actions if m["status"] == "failed" else actions[1:]:
            button = Gtk.Button(label=name, valign=Gtk.Align.CENTER)
            button.add_css_class("flat")
            button.connect("clicked", lambda _b, action=action: action(m["id"]))
            box.append(button)
        box.append(label)
        return box

    def scroll_to_end(self):
        adjustment = self.scroller.get_vadjustment()
        adjustment.set_value(adjustment.get_upper())
        return GLib.SOURCE_REMOVE

    def mark_read(self):
        """Tell the service what is in view: read now, and no notifications for it while it is."""
        viewing = self.current if self.is_active() and self.get_visible() else None
        self.app.viewing(viewing or "")
        if viewing:
            self.app.mark_read(viewing)

    # Sending

    def send(self, text):
        if not self.current:
            return False
        conversation = next((c for c in self.app.conversations if c.key == self.current), None)
        return self.app.call("Send", "(ss)", conversation.address if conversation else self.draft_address, text)

    def ask_number(self):
        entry = Gtk.Entry(placeholder_text="Phone number", input_purpose=Gtk.InputPurpose.PHONE,
                          activates_default=True)
        dialog = Adw.AlertDialog(heading="New Message", extra_child=entry, default_response="open",
                                 close_response="cancel")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("open", "Open")
        dialog.set_response_appearance("open", Adw.ResponseAppearance.SUGGESTED)

        def chosen(_dialog, response):
            number = clean_number(entry.get_text())
            if response == "open" and number:
                self.open(conversation_key(number), number)
        dialog.connect("response", chosen)
        dialog.present(self)
        entry.grab_focus()


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.add_main_option("open", 0, GLib.OptionFlags.NONE, GLib.OptionArg.STRING,
                             "Open a conversation (from a notification)", "CONVERSATION")
        self.window = None
        self.client = None
        self.data = {"state": "connecting", "phone": None, "messages": []}
        self.conversations = []
        self.shown_viewing = None
        self.reload_queued = False
        self.open_key = None

    def do_handle_local_options(self, options):
        key = options.lookup_value("open", GLib.VariantType("s"))
        if key is None:
            return -1
        self.register(None)
        if self.get_is_remote():  # already open: it shows the conversation
            self.activate_action("open", key)
            return 0
        self.open_key = key.get_string()
        return -1

    def do_startup(self):
        Adw.Application.do_startup(self)
        css = Gtk.CssProvider()
        css.load_from_string(CSS)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        action = Gio.SimpleAction.new("open", GLib.VariantType("s"))
        action.connect("activate", lambda _a, key: self.open(key.get_string()))
        self.add_action(action)
        quit_action = Gio.SimpleAction.new("quit", None)
        quit_action.connect("activate", lambda *_: self.quit())
        self.add_action(quit_action)
        self.set_accels_for_action("app.quit", ["<Control>q"])
        self.client = Client(self.queue_reload, self.on_presence)
        self.start_service()

    def do_activate(self):
        if not self.window:
            self.window = Window(self)
        self.window.present()
        if self.open_key:
            self.window.open(self.open_key)
            self.open_key = None
        self.window.mark_read()

    def open(self, key):
        self.activate()
        self.window.open(key)

    # The service

    def start_service(self):
        if not self.client.start():
            self.data["state"] = "gone"
        self.reload()

    def on_presence(self, present):
        if present:
            self.shown_viewing = None  # a restarted service doesn't know what is in view
            self.queue_reload()
        else:
            self.data["state"] = "gone"
            self.update()

    def queue_reload(self):
        if not self.reload_queued:
            self.reload_queued = True
            GLib.timeout_add(50, self.reload)

    def reload(self):
        self.reload_queued = False
        data, _error = self.client.snapshot()
        if data:
            self.data = data
            self.conversations = group(data["messages"], data.get("pinned", ()))
        self.update()
        return GLib.SOURCE_REMOVE

    def update(self):
        if self.window:
            self.window.update_status()
            self.window.refresh()
            self.window.mark_read()

    def call(self, method, signature, *args):
        result, error = self.client.call(method, signature, *args)
        if error:
            print(f"Messages: {method} failed: {error}", file=sys.stderr)
        return error is None

    def viewing(self, key):
        if key != self.shown_viewing and self.data["state"] != "gone":
            self.shown_viewing = key
            self.call("Viewing", "(s)", key)

    def mark_read(self, key):
        conversation = next((c for c in self.conversations if c.key == key), None)
        if conversation and conversation.unread():
            self.call("MarkRead", "(s)", key)


if __name__ == "__main__":
    GLib.set_application_name("Messages")
    sys.exit(App().run(sys.argv))
