#!/usr/bin/env python3
"""Notification daemon: popups at the top right, the volume/brightness level popup at the top centre, and a
history for the control panel's Notifications tab.

Implements org.freedesktop.Notifications. Popups slide and fade in, use the same Adwaita card and font as
the control panel and follow the light/dark scheme. Their shadow is drawn in CSS because Hyprland can't
shadow layer surfaces. Hovering a popup pauses its timeout; clicking it opens it (the app's default action);
right-click or the close button dismisses it. Popups that time out stay in the history until they are
opened, dismissed or cleared. The bar's bell (ironbar/status.sh) shows how many there are and panel.py
lists them.

The history and the Do Not Disturb switch are mirrored to STATE_FILE for the bar and the panel. They change
them through the dev.jasper.Notifications interface (Open, Dismiss, Clear, SetDnd) on the same bus name.
While Do Not Disturb is on, only critical notifications pop up; the rest go straight to the history.

Notifications from osd.sh (app name "osd") become the level popup instead and are never stored.
Needs python-gobject, gtk4 and gtk4-layer-shell.
"""
import ctypes
import html
import json
import os
import re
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
from gi.repository import Gdk, Gio, GLib, GObject, Gtk, Pango  # noqa: E402
from gi.repository import Gtk4LayerShell as LayerShell  # noqa: E402

try:  # PyGObject 3.50+ moved this into GLibUnix
    from gi.repository.GLibUnix import signal_add as unix_signal_add
except ImportError:
    unix_signal_add = GLib.unix_signal_add
try:  # Gio.DesktopAppInfo is deprecated in favour of GioUnix's
    gi.require_version("GioUnix", "2.0")
    from gi.repository.GioUnix import DesktopAppInfo
except (ValueError, ImportError):
    DesktopAppInfo = Gio.DesktopAppInfo

APP_ID = "dev.jasper.notifications"
STATE_FILE = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / f"{APP_ID}.json"
BAR_STATUS = Path.home() / ".config/ironbar/status.sh"

FDO_NAME, FDO_PATH, FDO_IFACE = "org.freedesktop.Notifications", "/org/freedesktop/Notifications", \
    "org.freedesktop.Notifications"
OWN_PATH, OWN_IFACE = "/dev/jasper/Notifications", "dev.jasper.Notifications"
INTERFACES = f"""
<node>
  <interface name="{FDO_IFACE}">
    <method name="GetCapabilities"><arg direction="out" type="as"/></method>
    <method name="Notify">
      <arg direction="in" type="s"/><arg direction="in" type="u"/><arg direction="in" type="s"/>
      <arg direction="in" type="s"/><arg direction="in" type="s"/><arg direction="in" type="as"/>
      <arg direction="in" type="a{{sv}}"/><arg direction="in" type="i"/>
      <arg direction="out" type="u"/>
    </method>
    <method name="CloseNotification"><arg direction="in" type="u"/></method>
    <method name="GetServerInformation">
      <arg direction="out" type="s"/><arg direction="out" type="s"/>
      <arg direction="out" type="s"/><arg direction="out" type="s"/>
    </method>
    <signal name="NotificationClosed"><arg type="u"/><arg type="u"/></signal>
    <signal name="ActionInvoked"><arg type="u"/><arg type="s"/></signal>
    <signal name="ActivationToken"><arg type="u"/><arg type="s"/></signal>
  </interface>
  <interface name="{OWN_IFACE}">
    <method name="Open"><arg direction="in" type="u"/></method>
    <method name="Dismiss"><arg direction="in" type="u"/></method>
    <method name="Clear"/>
    <method name="SetDnd"><arg direction="in" type="b"/></method>
  </interface>
</node>
"""
CAPABILITIES = ["actions", "body", "body-markup", "icon-static", "persistence", "sound",
                "x-canonical-private-synchronous"]

# NotificationClosed reasons
EXPIRED, DISMISSED, CLOSED_BY_APP = 1, 2, 3
LOW, NORMAL, CRITICAL = 0, 1, 2

DEFAULT_TIMEOUT = 6000  # ms
OSD_TIMEOUT = 1500
MAX_POPUPS = 4  # older ones leave the screen early but stay in the history
WIDTH, OSD_WIDTH = 360, 280
ICON_SIZE = 32
ANIMATION_MS = 250
SOUND, CRITICAL_SOUND = "message-new-instant", "dialog-warning"  # freedesktop sound theme names
# Room around the cards for their shadow; the layer margins push it outside the area the windows use, so the
# cards line up with the windows' top-right corner (gaps_out = 8 in hyprland.lua).
SHADOW, GAP = 16, 8

CSS = f"""
window.popups {{ background: transparent; }}
.column {{ padding: {SHADOW}px {SHADOW}px {SHADOW - GAP}px {SHADOW}px; }}
.card {{
  background: #ffffff;
  color: rgba(0, 0, 6, 0.8);
  border-radius: 12px;
  padding: 12px 14px;
  margin-bottom: {GAP}px;
  box-shadow: 0 0 12px rgba(0, 0, 6, 0.16);
  font-family: "MesloLGM Nerd Font Mono";
  font-size: 14px;
  transition: opacity {ANIMATION_MS}ms ease-out, transform {ANIMATION_MS}ms ease-out;
  animation: slide-in {ANIMATION_MS}ms ease-out;
}}
@keyframes slide-in {{ from {{ opacity: 0; transform: translateX(32px); }} }}
.card.leaving {{ opacity: 0; transform: translateX(32px); }}
.osd .card {{ animation-name: drop-in; padding: 12px 16px; }}
@keyframes drop-in {{ from {{ opacity: 0; transform: translateY(-12px); }} }}
.osd .card.leaving {{ transform: translateY(-12px); }}
.card.critical {{ box-shadow: inset 0 0 0 2px #e01b24, 0 0 12px rgba(0, 0, 6, 0.16); }}

.app {{ font-size: 12px; opacity: 0.55; }}
.summary {{ font-weight: 700; }}
.value {{ font-weight: 700; opacity: 0.55; }}
image.symbolic {{ opacity: 0.8; }}

button {{
  background: color-mix(in srgb, currentColor 8%, transparent);
  border: none; box-shadow: none; outline: none; color: inherit;
  border-radius: 8px; padding: 6px 10px; min-height: 0;
}}
button:hover {{ background: color-mix(in srgb, currentColor 14%, transparent); }}
button.close {{
  background: none; padding: 2px; min-width: 0; border-radius: 10px;
  opacity: 0; transition: opacity 150ms ease-out;
}}
.card:hover button.close {{ opacity: 0.55; }}
button.close:hover {{ opacity: 1; background: color-mix(in srgb, currentColor 10%, transparent); }}

progressbar trough {{ background: color-mix(in srgb, currentColor 15%, transparent); min-height: 6px; border-radius: 3px; }}
progressbar progress {{ background: #3584e4; min-height: 6px; border-radius: 3px; }}

@media (prefers-color-scheme: dark) {{
  .card {{ background: #36363a; color: #ffffff; box-shadow: 0 0 12px rgba(0, 0, 6, 0.45); }}
  .card.critical {{ box-shadow: inset 0 0 0 2px #e01b24, 0 0 12px rgba(0, 0, 6, 0.45); }}
}}
"""

MARKUP_TAG = re.compile(r"<(/?)([a-zA-Z]+)\b[^>]*?(/?)>")


def body_markup(text):
    """The spec's body markup as Pango markup: <b>, <i> and <u> kept, <br> as a newline, other tags dropped."""
    out, pos = [], 0
    for match in MARKUP_TAG.finditer(text):
        out.append(GLib.markup_escape_text(html.unescape(text[pos:match.start()])))
        pos = match.end()
        closing, name = match.group(1), match.group(2).lower()
        if name == "br":
            out.append("\n")
        elif name in ("b", "i", "u"):
            out.append(f"<{closing}{name}>")
    out.append(GLib.markup_escape_text(html.unescape(text[pos:])))
    markup = "".join(out).strip()
    try:
        Pango.parse_markup(markup, -1, "\0")
        return markup
    except GLib.Error:  # badly nested tags: show the text without them
        return GLib.markup_escape_text(plain_text(text))


def plain_text(text):
    return html.unescape(MARKUP_TAG.sub(lambda m: "\n" if m.group(2).lower() == "br" else "", text)).strip()


def image_from_hint(data):
    """A texture from the image-data hint, a (width, height, rowstride, has_alpha, bits, channels, data) struct."""
    width, height, rowstride, has_alpha, _bits, _channels, pixels = data
    memory_format = Gdk.MemoryFormat.R8G8B8A8 if has_alpha else Gdk.MemoryFormat.R8G8B8
    return Gdk.MemoryTexture.new(width, height, memory_format, GLib.Bytes.new(bytes(pixels)), rowstride)


def play_sound(hints, urgency):
    """Play the notification's sound (sound-file or sound-name hint), or the default one, unless it's
    low urgency or asks for silence. canberra-gtk-play goes through PipeWire, so it follows mute."""
    if hints.get("suppress-sound") or urgency == LOW:
        return
    if file := hints.get("sound-file"):
        args = ["-f", file]
    else:
        args = ["-i", hints.get("sound-name") or (CRITICAL_SOUND if urgency == CRITICAL else SOUND)]
    try:
        Gio.Subprocess.new(["canberra-gtk-play", "-d", "notification", *args], Gio.SubprocessFlags.STDERR_SILENCE)
    except GLib.Error as error:
        print(f"notifications: can't play a sound: {error.message}", file=sys.stderr)


class Notification:
    def __init__(self, nid, app, icon, summary, body, actions, hints, timeout):
        self.id = nid
        self.app = app
        self.summary = summary
        self.body = body
        self.time = time.time()
        # actions arrive flattened as [key, label, key, label, ...]
        self.actions = dict(zip(actions[::2], actions[1::2]))
        self.urgency = int(hints.get("urgency", NORMAL))
        self.transient = bool(hints.get("transient", False))
        self.resident = bool(hints.get("resident", False))
        self.value = hints.get("value")
        self.tag = hints.get("x-canonical-private-synchronous") or hints.get("synchronous") \
            or hints.get("x-dunst-stack-tag")
        self.desktop_entry = hints.get("desktop-entry", "")
        self.image = None  # Gdk.Texture
        self.icon = None  # Gio.Icon
        try:
            raw = hints.get("image-data") or hints.get("image_data") or hints.get("icon_data")
            if raw:
                self.image = image_from_hint(raw)
        except (TypeError, ValueError, GLib.Error):
            pass
        if not self.image:
            self.icon = self.find_icon(hints.get("image-path") or hints.get("image_path") or icon)
        if timeout < 0:
            timeout = 0 if self.urgency == CRITICAL else DEFAULT_TIMEOUT
        self.timeout = timeout
        self.can_open = "default" in self.actions

    def find_icon(self, name):
        """A Gio.Icon for an icon name, path or file:// URI, falling back to the sending app's own icon."""
        if name.startswith("file://"):
            name = GLib.filename_from_uri(name)[0]
        if name.startswith("/"):
            return Gio.FileIcon.new(Gio.File.new_for_path(name)) if os.path.exists(name) else None
        theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
        if name and theme.has_icon(name):
            return Gio.ThemedIcon.new(name)
        for entry in (self.desktop_entry, self.app.lower()):
            try:
                info = DesktopAppInfo.new(f"{entry}.desktop") if entry else None
            except TypeError:
                info = None
            if info and info.get_icon():
                return info.get_icon()
        return None

    def record(self):
        """The fields the bar and the panel read from STATE_FILE."""
        return {"id": self.id, "app": self.app, "summary": self.summary, "body": plain_text(self.body),
                "time": self.time, "urgency": self.urgency, "can_open": self.can_open}


class Popup(Gtk.Revealer):
    """One card. The revealer slides the cards below it out of the way; the card itself fades and slides in."""

    def __init__(self, daemon, notification, osd=False):
        super().__init__(transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN, transition_duration=ANIMATION_MS)
        self.daemon = daemon
        self.osd = osd
        self.timer = 0
        self.hovered = False
        self.leaving = False
        self.card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.card.add_css_class("card")
        self.card.set_size_request(OSD_WIDTH if osd else WIDTH, -1)
        self.set_child(self.card)

        click = Gtk.GestureClick(button=0)
        click.connect("released", self.on_click)
        self.card.add_controller(click)
        motion = Gtk.EventControllerMotion()
        motion.connect("enter", self.on_enter)
        motion.connect("leave", self.on_leave)
        self.card.add_controller(motion)
        self.show(notification)

    def show(self, n):
        """Fill the card with n's contents (also used to replace them) and restart its timeout."""
        self.n = n
        while child := self.card.get_first_child():
            self.card.remove(child)
        self.card.set_css_classes(["card"] + (["critical"] if n.urgency == CRITICAL else []))
        if self.osd:
            self.fill_osd(n)
        else:
            self.fill(n)
        self.start_timer()

    def icon_widget(self, n):
        if n.image:
            image = Gtk.Image.new_from_paintable(n.image)
        elif n.icon:
            image = Gtk.Image.new_from_gicon(n.icon)
            if isinstance(n.icon, Gio.ThemedIcon) and n.icon.get_names()[0].endswith("-symbolic"):
                image.add_css_class("symbolic")
        else:
            return None
        image.set_pixel_size(ICON_SIZE)
        image.set_valign(Gtk.Align.START)
        return image

    def fill(self, n):
        row = Gtk.Box(spacing=12)
        if icon := self.icon_widget(n):
            row.append(icon)
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        head = Gtk.Box()
        app = Gtk.Label(label=n.app or "Notification", xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END)
        app.add_css_class("app")
        head.append(app)
        close = Gtk.Button(icon_name="window-close-symbolic", valign=Gtk.Align.CENTER, tooltip_text="Dismiss")
        close.add_css_class("close")
        close.connect("clicked", lambda _b: self.daemon.dismiss(self.n.id))
        head.append(close)
        column.append(head)
        for text, css, markup, lines in ((n.summary, "summary", False, 2), (n.body, "body", True, 6)):
            if not text:
                continue
            label = Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, lines=lines,
                              ellipsize=Pango.EllipsizeMode.END, max_width_chars=1, hexpand=True)
            if markup:
                label.set_markup(body_markup(text))
            else:
                label.set_text(text)
            label.add_css_class(css)
            column.append(label)
        row.append(column)
        self.card.append(row)
        if isinstance(n.value, int):
            self.card.append(Gtk.ProgressBar(fraction=max(0, min(100, n.value)) / 100))
        buttons = [(key, label) for key, label in n.actions.items() if key != "default"]
        if buttons:
            box = Gtk.Box(spacing=8, homogeneous=True)
            for key, label in buttons:
                button = Gtk.Button(label=label)
                button.connect("clicked", lambda _b, k=key: self.daemon.invoke(self.n.id, k))
                box.append(button)
            self.card.append(box)

    def fill_osd(self, n):
        """Level popup from osd.sh: icon, name and percentage, with a bar underneath."""
        row = Gtk.Box(spacing=12)
        if icon := self.icon_widget(n):
            icon.set_pixel_size(20)
            icon.set_valign(Gtk.Align.CENTER)
            row.append(icon)
        title = Gtk.Label(label=n.summary, xalign=0, hexpand=True)
        title.add_css_class("summary")
        row.append(title)
        value = Gtk.Label(label=plain_text(n.body))
        value.add_css_class("value")
        row.append(value)
        self.card.append(row)
        if isinstance(n.value, int):
            self.card.append(Gtk.ProgressBar(fraction=max(0, min(100, n.value)) / 100))

    def start_timer(self):
        self.stop_timer()
        if self.n.timeout > 0 and not self.hovered:
            self.timer = GLib.timeout_add(self.n.timeout, self.on_timeout)

    def stop_timer(self):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0

    def on_timeout(self):
        self.timer = 0
        self.daemon.expire(self.n.id, self)
        return GLib.SOURCE_REMOVE

    def on_enter(self, *_):
        self.hovered = True
        self.stop_timer()

    def on_leave(self, *_):
        self.hovered = False
        self.start_timer()

    def on_click(self, gesture, _presses, _x, _y):
        if self.osd:
            self.daemon.expire(self.n.id, self)
        elif gesture.get_current_button() == Gdk.BUTTON_PRIMARY:
            self.daemon.open(self.n.id)
        else:
            self.daemon.dismiss(self.n.id)


class PopupColumn:
    """A layer surface holding a column of popups, newest on top. Hidden while empty."""

    def __init__(self, app, namespace, right):
        self.win = Gtk.Window(application=app, title=namespace)
        self.win.add_css_class("popups")
        LayerShell.init_for_window(self.win)
        LayerShell.set_namespace(self.win, namespace)
        LayerShell.set_layer(self.win, LayerShell.Layer.OVERLAY)
        LayerShell.set_keyboard_mode(self.win, LayerShell.KeyboardMode.NONE)
        LayerShell.set_anchor(self.win, LayerShell.Edge.TOP, True)
        LayerShell.set_margin(self.win, LayerShell.Edge.TOP, -SHADOW)
        if right:
            LayerShell.set_anchor(self.win, LayerShell.Edge.RIGHT, True)
            LayerShell.set_margin(self.win, LayerShell.Edge.RIGHT, GAP - SHADOW)
        else:
            self.win.add_css_class("osd")
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.box.add_css_class("column")
        self.win.set_child(self.box)

    def popups(self):
        child, found = self.box.get_first_child(), []
        while child:
            if not child.leaving:
                found.append(child)
            child = child.get_next_sibling()
        return found

    def add(self, popup):
        self.box.prepend(popup)
        self.win.present()
        GLib.idle_add(lambda: popup.set_reveal_child(True) and GLib.SOURCE_REMOVE)

    def remove(self, popup):
        """Fade and slide the card out, let the ones below move up, then drop it."""
        if popup.leaving:
            return
        popup.leaving = True
        popup.stop_timer()
        popup.card.add_css_class("leaving")
        popup.set_reveal_child(False)
        GLib.timeout_add(ANIMATION_MS + 20, self._drop, popup)

    def _drop(self, popup):
        self.box.remove(popup)
        if self.box.get_first_child() is None:
            self.win.set_visible(False)
        else:  # shrink the surface to the remaining cards
            self.win.set_default_size(-1, -1)
        return GLib.SOURCE_REMOVE


class Daemon(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.items = {}  # id -> Notification: the history and everything on screen
        self.popups = {}  # id -> Popup on screen
        self.osd = None
        self.dnd = False
        self.next_id = 1
        self.connection = None

    def do_startup(self):
        Gtk.Application.do_startup(self)
        self.hold()  # keep running with no windows open
        css = Gtk.CssProvider()
        css.load_from_string(CSS)
        Gtk.Settings.get_default().bind_property("gtk-interface-color-scheme", css, "prefers-color-scheme",
                                                 GObject.BindingFlags.SYNC_CREATE)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_USER)
        self.column = PopupColumn(self, "notifications", right=True)
        self.osd_column = PopupColumn(self, "osd", right=False)
        self.restore()

        self.connection = self.get_dbus_connection()
        node = Gio.DBusNodeInfo.new_for_xml(INTERFACES)
        for path, iface in ((FDO_PATH, FDO_IFACE), (OWN_PATH, OWN_IFACE)):
            self.connection.register_object(path, node.lookup_interface(iface), self.on_call, None, None)
        Gio.bus_own_name_on_connection(self.connection, FDO_NAME, Gio.BusNameOwnerFlags.REPLACE,
                                       None, self.on_name_lost)
        for signum in (signal.SIGINT, signal.SIGTERM):
            unix_signal_add(GLib.PRIORITY_DEFAULT, signum, lambda: self.quit() or GLib.SOURCE_REMOVE)

    def do_activate(self):
        pass  # a second start just finds this instance running

    def on_name_lost(self, _connection, name):
        print(f"{name} is owned by another notification daemon; stop it first", file=sys.stderr)
        self.quit()

    # D-Bus

    def on_call(self, _connection, _sender, _path, iface, method, params, invocation):
        args = params.unpack()
        reply = None
        try:
            if iface == FDO_IFACE:
                if method == "Notify":
                    reply = GLib.Variant("(u)", (self.notify(*args),))
                elif method == "CloseNotification":
                    self.close(args[0], CLOSED_BY_APP)
                elif method == "GetCapabilities":
                    reply = GLib.Variant("(as)", (CAPABILITIES,))
                elif method == "GetServerInformation":
                    reply = GLib.Variant("(ssss)", (APP_ID, "jasper", "1.0", "1.2"))
            elif method == "Open":
                self.open(args[0])
            elif method == "Dismiss":
                self.dismiss(args[0])
            elif method == "Clear":
                for nid in list(self.items):
                    self.close(nid, DISMISSED, save=False)
                self.save()
            elif method == "SetDnd":
                self.dnd = args[0]
                self.save()
        except Exception as error:  # keep the daemon alive and tell the caller
            invocation.return_dbus_error("org.freedesktop.DBus.Error.Failed", str(error))
            return
        invocation.return_value(reply)

    def signal(self, name, nid, value):
        if self.connection:
            signature = "(uu)" if isinstance(value, int) else "(us)"
            self.connection.emit_signal(None, FDO_PATH, FDO_IFACE, name, GLib.Variant(signature, (nid, value)))

    # Notifications

    def notify(self, app, replaces, icon, summary, body, actions, hints, timeout):
        if app == "osd":
            return self.show_osd(replaces, icon, summary, body, hints)
        nid = replaces if replaces in self.items else 0
        if not nid and (tag := hints.get("x-canonical-private-synchronous") or hints.get("synchronous")
                        or hints.get("x-dunst-stack-tag")):
            nid = next((n.id for n in self.items.values() if n.tag == tag and n.app == app), 0)
        if not nid:
            nid, self.next_id = self.next_id, self.next_id + 1
        n = Notification(nid, app, icon, summary, body, actions, hints, timeout)
        self.items[nid] = n
        if popup := self.popups.get(nid):
            popup.show(n)
        elif not self.dnd or n.urgency == CRITICAL:
            play_sound(hints, n.urgency)
            self.popups[nid] = Popup(self, n)
            self.column.add(self.popups[nid])
            for old in self.column.popups()[MAX_POPUPS:]:
                self.expire(old.n.id, old)
        elif n.transient:  # nowhere to show it
            del self.items[nid]
            self.signal("NotificationClosed", nid, EXPIRED)
            return nid
        self.save()
        return nid

    def show_osd(self, replaces, icon, summary, body, hints):
        n = Notification(replaces or 1, "osd", icon, summary, body, [], hints, OSD_TIMEOUT)
        if self.osd and not self.osd.leaving:
            self.osd.show(n)
        else:
            self.osd = Popup(self, n, osd=True)
            self.osd_column.add(self.osd)
        return n.id

    def expire(self, nid, popup):
        """A popup timed out (or made room for newer ones): take it off screen, keeping it in the history."""
        if popup.osd:
            self.osd_column.remove(popup)
            return
        self.column.remove(popup)
        if self.popups.get(nid) is popup:
            del self.popups[nid]
        n = self.items.get(nid)
        if n and n.transient:
            del self.items[nid]
            self.signal("NotificationClosed", nid, EXPIRED)
            self.save()

    def close(self, nid, reason, save=True):
        if popup := self.popups.pop(nid, None):
            self.column.remove(popup)
        if self.items.pop(nid, None):
            self.signal("NotificationClosed", nid, reason)
            if save:
                self.save()

    def dismiss(self, nid):
        self.close(nid, DISMISSED)

    def open(self, nid):
        """Run the notification's default action, if the app still listens for it, then remove it."""
        n = self.items.get(nid)
        if n and n.can_open:
            self.invoke(nid, "default")
        else:
            self.dismiss(nid)

    def invoke(self, nid, key):
        n = self.items.get(nid)
        if not n:
            return
        # An xdg-activation token lets the app raise its window
        context = Gdk.Display.get_default().get_app_launch_context()
        if token := context.get_startup_notify_id(None, []):
            self.signal("ActivationToken", nid, token)
        self.signal("ActionInvoked", nid, key)
        if not n.resident:
            self.dismiss(nid)

    # State for the bar and the panel

    def save(self):
        history = sorted((n for n in self.items.values() if not n.transient), key=lambda n: n.time, reverse=True)
        state = {"dnd": self.dnd, "notifications": [n.record() for n in history]}
        tmp = STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(state))
        tmp.replace(STATE_FILE)
        if BAR_STATUS.exists():
            subprocess.Popen([str(BAR_STATUS), "refresh", "notifications"], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)

    def restore(self):
        """Reload the history after a restart. The apps no longer listen for these, so they can't be opened."""
        try:
            state = json.loads(STATE_FILE.read_text())
        except (OSError, ValueError):
            return
        self.dnd = bool(state.get("dnd"))
        for record in state.get("notifications", []):
            n = Notification(record["id"], record["app"], "", record["summary"],
                             GLib.markup_escape_text(record["body"]), [], {"urgency": record["urgency"]}, 0)
            n.time, n.can_open = record["time"], False
            self.items[n.id] = n
        self.next_id = max(self.items, default=0) + 1


if __name__ == "__main__":
    sys.exit(Daemon().run(sys.argv))
