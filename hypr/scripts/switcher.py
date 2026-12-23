#!/usr/bin/env python3
"""Window switcher (Super+Tab): cycle through all windows, most recently used first.

Usage: switcher.py daemon        start the resident process (exec-once); it also takes the window previews
       switcher.py next|prev     open the switcher or move the selection (switcher.sh calls this)
       switcher.py commit        focus the selected window and close

Each window shows a preview and its app icon. Hold Super and press Tab (Shift+Tab goes back); releasing Super
focuses the selection (switcher.sh `release`). A quick Super+Tab jumps straight to the previous window.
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
import time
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
OPEN_FILE = STATE_DIR / "open"  # exists while the switcher is showing; switcher.sh checks it
RELEASED_FILE = STATE_DIR / "released"  # Super was let go; a late-starting `next` then switches at once
PREVIEW_DIR = STATE_DIR / "previews"
CAPTURE_SECONDS = 2
PREVIEW_SCALE = 0.4  # of the output's pixels; plenty for a 220 px wide card
CARD_WIDTH, PREVIEW_HEIGHT, ICON_SIZE = 220, 140, 32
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


def capture_focused(max_age=0):
    """Capture the focused window unless a picture newer than max_age seconds exists."""
    client = hyprctl_json("activewindow")
    if not client or not client.get("mapped") or client["class"] in IGNORED_CLASSES:
        return
    if client["workspace"]["id"] < 0:  # scratchpad: may be sliding in or out
        return
    path = preview_path(client["address"])
    if not path.exists() or time.time() - path.stat().st_mtime > max_age:
        capture(client)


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

    def do_startup(self):
        Gtk.Application.do_startup(self)
        PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
        OPEN_FILE.unlink(missing_ok=True)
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
        OPEN_FILE.unlink(missing_ok=True)
        Gtk.Application.do_shutdown(self)

    def tick(self):
        if not OPEN_FILE.exists():  # the overlay would end up in the picture
            capture_focused(max_age=CAPTURE_SECONDS - 0.5)
            alive = {c["address"] for c in hyprctl_json("clients") or []}
            for path in PREVIEW_DIR.glob("0x*.png"):
                if path.stem not in alive:
                    path.unlink(missing_ok=True)
        return GLib.SOURCE_CONTINUE

    def do_command_line(self, command_line):
        args = command_line.get_arguments()[1:]
        action = args[0] if args else "daemon"
        if action in ("next", "prev"):
            self.step(1 if action == "next" else -1)
        elif action == "commit":
            self.commit()
        elif action != "daemon":
            command_line.printerr_literal("usage: switcher.py [daemon|next|prev|commit]\n")
            return 2
        return 0

    def step(self, direction):
        if not OPEN_FILE.exists():
            capture_focused(max_age=1)
            self.items = windows()
            if len(self.items) < 2:
                return
            self.index = 0
            if not RELEASED_FILE.exists():
                self.build()
        elif not self.items:
            return
        self.index = (self.index + direction) % len(self.items)
        if RELEASED_FILE.exists():  # a quick tap: no need to show anything
            return self.commit()
        self.select()
        if not OPEN_FILE.exists():
            OPEN_FILE.touch()
            self.win.present()

    def build(self):
        if self.win is None:
            self.win = Gtk.Window(application=self, decorated=False, title="Window switcher")
            self.win.add_css_class("switcher")
            LayerShell.init_for_window(self.win)
            LayerShell.set_namespace(self.win, "switcher")
            LayerShell.set_layer(self.win, LayerShell.Layer.OVERLAY)
            LayerShell.set_keyboard_mode(self.win, LayerShell.KeyboardMode.NONE)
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
        for card in self.cards:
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

    def commit(self):
        OPEN_FILE.unlink(missing_ok=True)
        if self.win is not None:
            self.win.set_visible(False)
        if self.items:
            address = self.items[self.index]["address"]
            subprocess.run(["hyprctl", "dispatch", f'hl.dsp.focus({{ window = "address:{address}" }})'],
                           capture_output=True)
        self.items = []


if __name__ == "__main__":
    sys.exit(Switcher().run(sys.argv))
