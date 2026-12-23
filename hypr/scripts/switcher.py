#!/usr/bin/env python3
"""Window switcher (Super+Tab): cycle through all windows, most recently used first.

Usage: switcher.py daemon        start the resident process (exec-once); it also takes the window previews
       switcher.py next|prev     open the switcher or move the selection (switcher.sh calls this)
       switcher.py commit        focus the selected window and close

Each window shows a preview and its app icon. Hold Super and press Tab (Shift+Tab goes back); releasing Super
focuses the selection, Esc cancels, and clicking a card picks it. A quick Super+Tab jumps straight to the
previous window. The key binds talk to the resident process through a FIFO (switcher.sh), so there is no
Python start-up delay; while it shows it holds the keyboard, which is how it notices Super being released.
Previews come from grim: the focused window is captured every couple of seconds and kept in the runtime
directory, so windows on other workspaces show how they were last seen. Needs python-gobject, gtk4,
gtk4-layer-shell, grim and Hyprland (hyprctl).
"""
import ctypes
import json
import os
import signal
import subprocess
import sys
from pathlib import Path

ctypes.CDLL("libgtk4-layer-shell.so")  # must be loaded before libwayland-client, so before Gtk

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gtk4LayerShell", "1.0")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, GObject, Gtk, Pango  # noqa: E402
from gi.repository import Gtk4LayerShell as LayerShell  # noqa: E402

try:  # PyGObject 3.50+ moved these into GLibUnix and GioUnix
    gi.require_version("GioUnix", "2.0")
    from gi.repository.GLibUnix import signal_add as unix_signal_add
    from gi.repository.GioUnix import DesktopAppInfo
except (ImportError, ValueError):
    unix_signal_add = GLib.unix_signal_add
    DesktopAppInfo = Gio.DesktopAppInfo

APP_ID = "dev.jasper.switcher"
STATE_DIR = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / APP_ID
FIFO = STATE_DIR / "commands"  # switcher.sh writes next / prev / commit lines here
PREVIEW_DIR = STATE_DIR / "previews"
CAPTURE_SECONDS = 1  # previews are at most this old; opening never waits for a capture
PREVIEW_SCALE = 0.4  # of the output's pixels; plenty for a 220 px wide card
CARD_WIDTH, PREVIEW_HEIGHT, ICON_SIZE = 220, 140, 32
SUPER = Gdk.ModifierType.SUPER_MASK | Gdk.ModifierType.META_MASK
IGNORED_CLASSES = ("dev.jasper.panel", "dev.jasper.launcher")

CSS = b"""
window.switcher { background: transparent; }
.tray {
  background: #ffffff; color: rgba(0, 0, 6, 0.8); border-radius: 16px; padding: 12px;
  font-family: "MesloLGM Nerd Font Mono"; font-size: 13px;
}
.card { padding: 10px; border-radius: 12px; }
.card.selected { background: rgba(53, 132, 228, 0.25); }
.preview { background: rgba(0, 0, 6, 0.06); border-radius: 8px; }
.name { font-weight: 700; }
.sub { opacity: 0.55; font-size: 12px; }
@media (prefers-color-scheme: dark) {
  .tray { background: #36363a; color: #ffffff; }
  .preview { background: rgba(255, 255, 255, 0.08); }
}
"""


def hyprctl_json(*args):
    try:
        return json.loads(subprocess.run(["hyprctl", "-j", *args], capture_output=True, text=True).stdout)
    except (OSError, json.JSONDecodeError):
        return None


def windows():
    """Mapped, switchable windows, most recently focused first."""
    clients = hyprctl_json("clients") or []
    clients = [c for c in clients if c["mapped"] and not c["hidden"] and c["class"] not in IGNORED_CLASSES]
    return sorted(clients, key=lambda c: c["focusHistoryID"])


def preview_path(address):
    return PREVIEW_DIR / f"{address}.png"


def capture(client):
    """Save a small picture of a window that is on screen."""
    x, y = client["at"]
    w, h = client["size"]
    if w < 1 or h < 1:
        return
    path = preview_path(client["address"])
    try:
        subprocess.run(["grim", "-s", str(PREVIEW_SCALE), "-g", f"{x},{y} {w}x{h}", f"{path}.tmp"],
                       capture_output=True, check=True)
        os.replace(f"{path}.tmp", path)
    except (OSError, subprocess.CalledProcessError):
        pass


def capture_focused(previous):
    """Capture the focused window once it has been focused, on its own workspace, for two checks in a row
    (a workspace slide or a focus change in progress would otherwise end up in the picture).
    Returns the address to pass in next time."""
    client = hyprctl_json("activewindow")
    workspace = hyprctl_json("activeworkspace")
    if not client or not client.get("mapped") or client["class"] in IGNORED_CLASSES or not workspace:
        return None
    if client["address"] == previous and client["workspace"]["id"] == workspace["id"] > 0:
        capture(client)
    return client["address"]


class Icons:
    """Finds the app icon for a window class through the desktop entries."""

    def __init__(self):
        self.by_name = {}
        for info in Gio.AppInfo.get_all():
            names = {info.get_id().removesuffix(".desktop").lower()}
            if isinstance(info, DesktopAppInfo) and (wm_class := info.get_startup_wm_class()):
                names.add(wm_class.lower())
            for name in names:
                self.by_name.setdefault(name, info)

    def image(self, window_class, size):
        info = self.by_name.get(window_class.lower())
        if info and info.get_icon():
            image = Gtk.Image.new_from_gicon(info.get_icon())
        elif Gtk.IconTheme.get_for_display(Gdk.Display.get_default()).has_icon(window_class.lower()):
            image = Gtk.Image.new_from_icon_name(window_class.lower())
        else:
            image = Gtk.Image.new_from_icon_name("application-x-executable")
        image.set_pixel_size(size)
        return image


class Switcher(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.win = None
        self.items = []
        self.cards = []
        self.index = 0
        self.icons = None
        self.settled = None  # the window the last check found focused

    def do_startup(self):
        Gtk.Application.do_startup(self)
        PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
        for old in PREVIEW_DIR.glob("*.png"):
            old.unlink()
        FIFO.unlink(missing_ok=True)
        os.mkfifo(FIFO, 0o600)
        self.fifo_fd = os.open(FIFO, os.O_RDWR | os.O_NONBLOCK)  # read-write, so it never sees EOF
        GLib.io_add_watch(self.fifo_fd, GLib.PRIORITY_DEFAULT, GLib.IOCondition.IN, self.on_fifo)
        css = Gtk.CssProvider()
        css.load_from_data(CSS)
        Gtk.Settings.get_default().bind_property("gtk-interface-color-scheme", css, "prefers-color-scheme",
                                                 GObject.BindingFlags.SYNC_CREATE)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_USER)
        self.icons = Icons()
        self.hold()  # stay resident between uses
        for signum in (signal.SIGINT, signal.SIGTERM):
            unix_signal_add(GLib.PRIORITY_DEFAULT, signum, lambda: self.quit() or GLib.SOURCE_REMOVE)
        GLib.timeout_add_seconds(CAPTURE_SECONDS, self.tick)

    def do_shutdown(self):
        FIFO.unlink(missing_ok=True)
        Gtk.Application.do_shutdown(self)

    def tick(self):
        if not self.showing():  # the overlay would end up in the picture
            self.settled = capture_focused(self.settled)
            alive = {c["address"] for c in hyprctl_json("clients") or []}
            for path in PREVIEW_DIR.glob("0x*.png"):
                if path.stem not in alive:
                    path.unlink(missing_ok=True)
        return GLib.SOURCE_CONTINUE

    def showing(self):
        return self.win is not None and self.win.get_visible()

    def on_fifo(self, fd, _condition):
        for command in os.read(fd, 256).decode().split():
            self.handle(command)
        return GLib.SOURCE_CONTINUE

    def do_command_line(self, command_line):
        args = command_line.get_arguments()[1:]
        action = args[0] if args else "daemon"
        if action not in ("daemon", "next", "prev", "commit"):
            command_line.printerr_literal("usage: switcher.py [daemon|next|prev|commit]\n")
            return 2
        self.handle(action)
        return 0

    def handle(self, action):
        if action in ("next", "prev"):
            self.step(1 if action == "next" else -1)
        elif action == "commit":
            self.commit()
        elif action == "cancel":
            self.close()

    def step(self, direction):
        if not self.showing():
            self.items = windows()
            if len(self.items) < 2:
                return
            self.index = 0
            self.build()
        elif not self.items:
            return
        self.index = (self.index + direction) % len(self.items)
        self.select()
        if not self.showing():
            self.win.present()

    def build(self):
        if self.win is None:
            self.win = Gtk.Window(application=self, decorated=False, title="Window switcher")
            self.win.add_css_class("switcher")
            LayerShell.init_for_window(self.win)
            LayerShell.set_namespace(self.win, "switcher")
            LayerShell.set_layer(self.win, LayerShell.Layer.OVERLAY)
            LayerShell.set_keyboard_mode(self.win, LayerShell.KeyboardMode.EXCLUSIVE)
            keys = Gtk.EventControllerKey()
            keys.connect("key-pressed", self.on_key)
            keys.connect("key-released", self.on_key_released)
            keys.connect("modifiers", lambda _c, state: self.on_modifiers(state))
            self.win.add_controller(keys)
            self.win.connect("notify::is-active", self.on_active)
            self.scroller = Gtk.ScrolledWindow(vscrollbar_policy=Gtk.PolicyType.NEVER,
                                               hscrollbar_policy=Gtk.PolicyType.EXTERNAL,
                                               propagate_natural_width=True, propagate_natural_height=True)
            self.scroller.add_css_class("tray")
            self.win.set_child(self.scroller)
            self.box = Gtk.Box(spacing=6)
            self.scroller.set_child(self.box)
        monitor = Gdk.Display.get_default().get_monitors().get_item(0)
        self.scroller.set_max_content_width(monitor.get_geometry().width - 120)
        while child := self.box.get_first_child():
            self.box.remove(child)
        self.cards = [self.card(client) for client in self.items]
        for i, card in enumerate(self.cards):
            click = Gtk.GestureClick()
            click.connect("released", lambda *_args, i=i: self.pick(i))
            card.add_controller(click)
            self.box.append(card)

    def card(self, client):
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        card.add_css_class("card")
        card.set_size_request(CARD_WIDTH, -1)
        frame = Gtk.Box(overflow=Gtk.Overflow.HIDDEN, halign=Gtk.Align.FILL, valign=Gtk.Align.FILL)
        frame.add_css_class("preview")
        frame.set_size_request(CARD_WIDTH - 20, PREVIEW_HEIGHT)
        picture = self.preview(client)
        frame.append(picture or self.icons.image(client["class"], 64))
        frame.get_first_child().set_hexpand(True)
        card.append(frame)
        row = Gtk.Box(spacing=8)
        row.append(self.icons.image(client["class"], ICON_SIZE))
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER)
        title = Gtk.Label(label=client["title"] or client["class"], xalign=0, ellipsize=Pango.EllipsizeMode.END,
                      max_width_chars=22)
        title.add_css_class("name")
        text.append(title)
        sub = Gtk.Label(label=f"{client['class']} · workspace {client['workspace']['name']}", xalign=0,
                        ellipsize=Pango.EllipsizeMode.END, max_width_chars=22)
        sub.add_css_class("sub")
        text.append(sub)
        row.append(text)
        card.append(row)
        return card

    def on_modifiers(self, state):
        if self.showing() and not state & SUPER:
            self.commit()

    def on_active(self, win, _param):
        # Super may already be up if the tap was quick; the keyboard state tells us once we have focus.
        if win.is_active() and self.showing():
            keyboard = Gdk.Display.get_default().get_default_seat().get_keyboard()
            self.on_modifiers(keyboard.get_modifier_state())

    def on_key(self, _controller, keyval, _keycode, _state):
        key = Gdk.keyval_name(keyval)
        if key == "Escape":
            self.close()
        elif key in ("Tab", "Right"):
            self.step(1)
        elif key in ("ISO_Left_Tab", "Left"):
            self.step(-1)
        elif key in ("Return", "KP_Enter"):
            self.commit()
        else:
            return False
        return True

    def on_key_released(self, _controller, keyval, _keycode, _state):
        if Gdk.keyval_name(keyval) in ("Super_L", "Super_R") and self.showing():
            self.commit()

    def pick(self, index):
        self.index = index
        self.commit()

    @staticmethod
    def preview(client):
        """The saved picture of a window scaled to fit the card (a big one must not make the card taller)."""
        try:
            pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(preview_path(client["address"])),
                                                             CARD_WIDTH - 20, PREVIEW_HEIGHT, True)
        except GLib.Error:
            return None
        return Gtk.Picture.new_for_paintable(Gdk.Texture.new_for_pixbuf(pixbuf))

    def select(self):
        for i, card in enumerate(self.cards):
            (card.add_css_class if i == self.index else card.remove_css_class)("selected")
        GLib.idle_add(self.scroll_to_selected)

    def scroll_to_selected(self):
        card = self.cards[self.index]
        adjustment = self.scroller.get_hadjustment()
        left, width, view = card.get_allocation().x, card.get_width(), adjustment.get_page_size()
        if left < adjustment.get_value():
            adjustment.set_value(left)
        elif left + width > adjustment.get_value() + view:
            adjustment.set_value(left + width - view)
        return GLib.SOURCE_REMOVE

    def close(self):
        if self.win is not None:
            self.win.set_visible(False)
        self.items = []

    def commit(self):
        if not self.showing():
            return
        address = self.items[self.index]["address"]
        self.close()
        subprocess.run(["hyprctl", "dispatch", f'hl.dsp.focus({{ window = "address:{address}" }})'],
                       capture_output=True)


if __name__ == "__main__":
    sys.exit(Switcher().run(sys.argv))
