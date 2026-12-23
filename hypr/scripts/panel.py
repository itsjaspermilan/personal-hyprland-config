#!/usr/bin/env python3
"""Control panel popup: Notifications, Wi-Fi, Bluetooth, Volume, Power and Session.

Usage: panel.py [notifications|wifi|bluetooth|volume|power|session]

The bar's control icons act as the tab bar. Clicking one opens the panel on that tab, clicking it again
closes the panel, and clicking another icon switches tabs. The open tab is written to TAB_FILE and the bar's
watchers are woken, so ironbar/status.sh can highlight the matching icon.

Keys: Left/Right switch tabs, Up/Down move, Enter selects, +/- change the volume, Delete dismisses a
notification, Esc closes. The Notifications tab lists hypr/scripts/notifications.py's history.
The Session tab also has the Dark style switch and the wallpaper picker (hypr/scripts/theme.sh).
Needs python-gobject and gtk4. Hyprland places the window with the rule for class dev.jasper.panel.
"""
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib, GObject, Gtk, Pango  # noqa: E402

try:  # PyGObject 3.50+ moved this into GLibUnix
    from gi.repository.GLibUnix import signal_add as unix_signal_add
except ImportError:
    unix_signal_add = GLib.unix_signal_add

APP_ID = "dev.jasper.panel"
TABS = [  # (name, title); names match the ironbar module names
    ("notifications", "Notifications"),
    ("wifi", "Wi-Fi"),
    ("bluetooth", "Bluetooth"),
    ("volume", "Volume"),
    ("power", "Power profile"),
    ("session", "Session"),
]
TAB_FILE = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / f"{APP_ID}.tab"
BAR_STATUS = Path.home() / ".config/ironbar/status.sh"
THEME_SCRIPT = Path(__file__).resolve().parent / "theme.sh"
# notifications.py: its history file and its own D-Bus interface (on the standard notifications name)
NOTIFY_STATE = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "dev.jasper.notifications.json"
NOTIFY_BUS = ("org.freedesktop.Notifications", "/dev/jasper/Notifications", "dev.jasper.Notifications")
WIDTH, BODY_HEIGHT = 300, 350
VOLUME_STEP = 5

# Adwaita colours (popover card, 4% hover, accent at 25% for the selected row). The provider follows the
# GNOME color-scheme, so the dark block applies live when hypr/scripts/theme.sh switches it.
CSS = b"""
window.panel { background: transparent; }
.card {
  background: #ffffff;
  border-radius: 12px;
  padding: 10px;
  color: rgba(0, 0, 6, 0.8);
  font-family: "MesloLGM Nerd Font Mono";
  font-size: 14px;
}
.title { font-weight: 700; font-size: 16px; padding: 0 6px 8px 6px; }
list, row { background: transparent; }
row { padding: 7px 10px; border-radius: 8px; }
row:hover { background: color-mix(in srgb, currentColor 4%, transparent); }
row:selected, row:focus { background: rgba(53, 132, 228, 0.25); outline: none; }
.sub, .status { opacity: 0.55; font-size: 12px; }
.status { padding: 6px 6px 0 6px; }
entry {
  background: rgba(0, 0, 6, 0.06); color: inherit; border-radius: 10px; padding: 6px 10px; margin-bottom: 6px;
  outline: 2px solid transparent; outline-offset: -2px;
}
entry:focus-within { outline-color: rgba(53, 132, 228, 0.5); }
scale { margin: 0 4px 6px 4px; }
scale trough { background: color-mix(in srgb, currentColor 15%, transparent); min-height: 8px; border-radius: 4px; }
scale highlight { background: #3584e4; border-radius: 4px; }
scale slider {
  background: #ffffff; min-width: 18px; min-height: 18px; border-radius: 9px;
  box-shadow: 0 0 0 1px rgba(0, 0, 6, 0.2), 0 1px 3px rgba(0, 0, 6, 0.2);
}
@media (prefers-color-scheme: dark) {
  .card { background: #36363a; color: #ffffff; }
  entry { background: rgba(255, 255, 255, 0.1); }
}
"""


def run(*args):
    """Run a command and return its stdout, or "" if it is missing or fails to start."""
    try:
        return subprocess.run(args, capture_output=True, text=True).stdout
    except OSError:
        return ""


def succeeded(*args):
    try:
        return subprocess.run(args, capture_output=True).returncode == 0
    except OSError:
        return False


def in_background(work, done=None):
    """Run work() on a thread so the UI never blocks, then pass its result to done() on the main loop."""
    def target():
        result = work()
        if done:
            GLib.idle_add(deliver, result)

    def deliver(result):
        done(result)
        return GLib.SOURCE_REMOVE
    threading.Thread(target=target, daemon=True).start()


def nm_fields(line):
    """Split a line of `nmcli -t` output on ':' while honouring its '\\:' and '\\\\' escapes."""
    fields, current, chars = [], [], iter(line)
    for ch in chars:
        if ch == "\\":
            current.append(next(chars, ""))
        elif ch == ":":
            fields.append("".join(current))
            current = []
        else:
            current.append(ch)
    fields.append("".join(current))
    return fields


def battery():
    """(capacity, status) of the first battery, or None on machines without one."""
    for bat in sorted(Path("/sys/class/power_supply").glob("BAT*")):
        return (bat / "capacity").read_text().strip(), (bat / "status").read_text().strip()
    return None


class Bar:
    """Keeps the bar's control icons in step with the panel (see ironbar/status.sh)."""

    def __init__(self):
        self._refresh_queued = False

    def show_tab(self, name):
        TAB_FILE.write_text(name)
        self._signal()

    def clear_tab(self):
        TAB_FILE.unlink(missing_ok=True)
        self._signal()

    def refresh(self):
        """Re-read the icon states soon. Coalesced, so dragging the volume slider doesn't flood the bar."""
        if not self._refresh_queued:
            self._refresh_queued = True
            GLib.timeout_add(100, self._flush)

    def _flush(self):
        self._refresh_queued = False
        self._signal()
        return GLib.SOURCE_REMOVE

    @staticmethod
    def _signal():
        succeeded(str(BAR_STATUS), "refresh")


class Page(Gtk.Box):
    """A titled, keyboard-navigable list with an optional status line underneath."""

    def __init__(self, title, bar):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.bar = bar
        heading = Gtk.Label(label=title, xalign=0)
        heading.add_css_class("title")
        self.append(heading)
        self.extra = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.append(self.extra)
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.list.connect("row-activated", lambda _list, row: row.action and row.action())
        scroller = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroller.set_child(self.list)
        self.append(scroller)
        self.status = Gtk.Label(xalign=0, wrap=True, max_width_chars=34)
        self.status.add_css_class("status")
        self.append(self.status)

    def refresh(self):
        """Reload the page's contents; called whenever the tab is shown."""

    def set_status(self, text):
        self.status.set_text(text)

    def clear(self):
        while row := self.list.get_row_at_index(0):
            self.list.remove(row)

    def add(self, text, sub="", action=None, marked=False):
        box = Gtk.Box(spacing=8)
        box.append(Gtk.Label(label="\uf00c" if marked else "", width_chars=2))
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        column.append(Gtk.Label(label=text, xalign=0, ellipsize=Pango.EllipsizeMode.END))
        if sub:
            sub_label = Gtk.Label(label=sub, xalign=0, ellipsize=Pango.EllipsizeMode.END)
            sub_label.add_css_class("sub")
            column.append(sub_label)
        box.append(column)
        row = Gtk.ListBoxRow(child=box)
        row.action = action
        self.list.append(row)
        return row

    def focus_first(self):
        if row := self.list.get_row_at_index(0):
            self.list.select_row(row)
            row.grab_focus()


class NotificationsPage(Page):
    """The notification history, newest first. Follows the daemon's state file, so it updates live."""

    def __init__(self, bar, app):
        super().__init__("Notifications", bar)
        self.app = app
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        self.reload_queued = False
        self.monitor = Gio.File.new_for_path(str(NOTIFY_STATE)).monitor_file(Gio.FileMonitorFlags.NONE)
        self.monitor.connect("changed", self.on_state_changed)

    def on_state_changed(self, *_):
        # The daemon replaces the file, which arrives as several events; reload once for all of them.
        if self.get_mapped() and not self.reload_queued:
            self.reload_queued = True
            GLib.timeout_add(50, lambda: setattr(self, "reload_queued", False) or self.refresh())

    def call(self, method, params=None):
        """Call notifications.py without waiting for it (its changes come back through the state file)."""
        self.bus.call(*NOTIFY_BUS, method, params, None, Gio.DBusCallFlags.NONE, -1, None, None)

    def refresh(self):
        try:
            state = json.loads(NOTIFY_STATE.read_text())
        except (OSError, json.JSONDecodeError):
            state = None
        selected = self.list.get_selected_row()
        index = selected.get_index() if selected else 0
        self.clear()
        if state is None:
            self.set_status("The notification daemon isn't running")
            return
        dnd, items = state["dnd"], state["notifications"]
        self.add("Do not disturb", f"Enter to turn {'off' if dnd else 'on'}",
                 lambda: self.call("SetDnd", GLib.Variant("(b)", (not dnd,))), marked=dnd)
        if items:
            self.add("Clear all", action=lambda: self.call("Clear"))
        for n in items:
            sub = " · ".join(part for part in (when(n["time"]), n["app"], n["body"].replace("\n", " ")) if part)
            row = self.add(n["summary"] or n["app"], sub, lambda n=n: self.open(n))
            row.nid = n["id"]
            row.get_child().set_tooltip_text(n["body"] or None)
        self.set_status("Enter opens, Delete dismisses" if items else "No notifications")
        row = self.list.get_row_at_index(min(index, len(items) + (1 if items else 0)))
        self.list.select_row(row)
        row.grab_focus()

    def open(self, n):
        self.call("Open", GLib.Variant("(u)", (n["id"],)))
        if n["can_open"]:
            self.app.quit()  # the app raises its window

    def dismiss_selected(self):
        row = self.list.get_selected_row()
        if row and hasattr(row, "nid"):
            self.call("Dismiss", GLib.Variant("(u)", (row.nid,)))


def when(timestamp):
    """Short time for the notification list: 3:05 PM today, otherwise Dec 21."""
    t = time.localtime(timestamp)
    return time.strftime("%-I:%M %p" if t[:3] == time.localtime()[:3] else "%b %-d", t)


class WifiPage(Page):
    def __init__(self, bar):
        super().__init__("Wi-Fi", bar)
        self.pending_ssid = None
        self.scanned = False
        self.entry = Gtk.Entry(visibility=False, visible=False)
        self.entry.connect("activate", self.submit_password)
        self.extra.append(self.entry)

    def refresh(self):
        self.scanned = False
        self.load()

    def load(self, rescan=False):
        """Read the Wi-Fi state. Scans only when asked, or when we're not connected to anything."""
        def fetch():
            enabled = run("nmcli", "-t", "-f", "WIFI", "general").strip() == "enabled"
            profiles, active = [], set()
            for line in run("nmcli", "-t", "-f", "NAME,TYPE,TIMESTAMP,ACTIVE", "connection", "show").splitlines():
                fields = nm_fields(line)
                if len(fields) == 4 and fields[1] == "802-11-wireless":
                    profiles.append((fields[0], int(fields[2] or 0)))
                    if fields[3] == "yes":
                        active.add(fields[0])
            scan = enabled and (rescan or not active)
            networks = {}
            for line in run("nmcli", "-t", "-f", "SSID,SIGNAL,SECURITY", "device", "wifi", "list",
                            "--rescan", "yes" if scan else "no").splitlines():
                fields = nm_fields(line)
                if len(fields) >= 3 and fields[0] and fields[0] not in networks:
                    networks[fields[0]] = (fields[1], bool(fields[2]))
            return enabled, networks, profiles, active, scan
        self.set_status("Scanning..." if rescan else "")
        in_background(fetch, self.fill)

    def fill(self, data):
        enabled, networks, profiles, active, scanned = data
        self.scanned = self.scanned or scanned
        self.clear()
        self.add(f"Wi-Fi is {'on' if enabled else 'off'}", f"Enter to turn {'off' if enabled else 'on'}",
                 lambda: self.set_enabled(not enabled))
        profiles.sort(key=lambda p: (p[0] not in active, -p[1]))
        known = {name for name, _ in profiles}
        for name, used in profiles:
            if name not in active and name not in networks and not used:
                continue  # a profile that never connected and isn't nearby is just clutter
            strength, secured = networks.get(name, (None, True))
            sub = ("connected" if name in active else "in range" if strength else "out of range")
            if strength:
                sub += f"  {strength}%"
            self.add(name, sub, lambda s=name: self.run_connect(s, "nmcli", "connection", "up", "id", s),
                     marked=name in active)
            if name in active and secured:
                self.add("Show password", name, lambda s=name: self.show_password(s))
        if enabled:
            self.add("Scan for networks", action=lambda: self.load(rescan=True))
            if self.scanned:
                for ssid, (strength, secured) in networks.items():
                    if ssid not in known:
                        sub = f"{strength}%" + ("  \uf023" if secured else "")
                        self.add(ssid, sub, lambda s=ssid, p=secured: self.connect_to(s, False, p))
        self.focus_first()

    def show_password(self, name):
        def done(password):
            self.set_status(f"{name}: {password.strip()}" if password.strip() else f"No saved password for {name}")
        in_background(lambda: run("nmcli", "-s", "-g", "802-11-wireless-security.psk",
                                  "connection", "show", "id", name), done)

    def set_enabled(self, on):
        def done(_):
            self.bar.refresh()
            GLib.timeout_add(1200, lambda: self.load() or GLib.SOURCE_REMOVE)
        in_background(lambda: run("nmcli", "radio", "wifi", "on" if on else "off"), done)

    def connect_to(self, ssid, saved, secured):
        if saved:
            self.run_connect(ssid, "nmcli", "connection", "up", "id", ssid)
        elif secured:
            self.pending_ssid = ssid
            self.entry.set_text("")
            self.entry.set_placeholder_text(f"Password for {ssid}, then Enter")
            self.entry.set_visible(True)
            self.entry.grab_focus()
        else:
            self.run_connect(ssid, "nmcli", "device", "wifi", "connect", ssid)

    def submit_password(self, entry):
        ssid, self.pending_ssid = self.pending_ssid, None
        entry.set_visible(False)
        self.run_connect(ssid, "nmcli", "device", "wifi", "connect", ssid, "password", entry.get_text())

    def cancel_password(self):
        self.pending_ssid = None
        self.entry.set_visible(False)
        self.list.grab_focus()

    def run_connect(self, ssid, *command):
        self.set_status(f"Connecting to {ssid}...")

        def done(ok):
            self.set_status("Connected" if ok else f"Could not connect to {ssid}")
            self.bar.refresh()
            self.load()
        in_background(lambda: succeeded(*command), done)


class BluetoothPage(Page):
    def __init__(self, bar):
        super().__init__("Bluetooth", bar)

    def refresh(self):
        def fetch():
            powered = "Powered: yes" in run("bluetoothctl", "show")
            connected = {line.split(" ", 2)[1] for line in run("bluetoothctl", "devices", "Connected").splitlines()
                         if line.startswith("Device ")}
            devices = []
            for line in run("bluetoothctl", "devices", "Paired").splitlines():
                parts = line.split(" ", 2)
                if len(parts) == 3:
                    devices.append((parts[1], parts[2], parts[1] in connected))
            return powered, devices
        in_background(fetch, self.fill)

    def fill(self, data):
        powered, devices = data
        self.clear()
        self.add(f"Bluetooth is {'on' if powered else 'off'}", f"Enter to turn {'off' if powered else 'on'}",
                 lambda: self.set_powered(not powered))
        for mac, name, connected in devices:
            self.add(name, "connected" if connected else "paired",
                     lambda m=mac, c=connected: self.set_connected(m, not c), marked=connected)
        self.set_status("No paired devices. Pair with: kitty -e bluetoothctl" if powered and not devices else "")
        self.focus_first()

    def set_powered(self, on):
        def work():
            if on:
                run("rfkill", "unblock", "bluetooth")
            run("bluetoothctl", "power", "on" if on else "off")
        in_background(work, lambda _: (self.bar.refresh(), self.refresh()))

    def set_connected(self, mac, connect):
        self.set_status("Connecting..." if connect else "Disconnecting...")
        in_background(lambda: run("bluetoothctl", "connect" if connect else "disconnect", mac),
                      lambda _: (self.set_status(""), self.bar.refresh(), self.refresh()))


class VolumePage(Page):
    def __init__(self, bar):
        super().__init__("Volume", bar)
        self.scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 1)
        self.scale.set_can_focus(False)
        self.scale.set_draw_value(True)
        self.scale.connect("value-changed", self.on_scale)
        self.extra.append(self.scale)
        self.updating = False

    def on_scale(self, scale):
        if not self.updating:
            run("wpctl", "set-volume", "-l", "1", "@DEFAULT_AUDIO_SINK@", f"{int(scale.get_value())}%")
            self.bar.refresh()

    def step(self, delta):
        self.scale.set_value(max(0, min(100, self.scale.get_value() + delta)))

    def refresh(self):
        def fetch():
            out = run("wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@")  # "Volume: 0.45 [MUTED]"
            match = re.search(r"Volume: ([\d.]+)", out)
            volume = float(match.group(1)) * 100 if match else 0
            try:
                sinks = json.loads(run("pactl", "-f", "json", "list", "sinks") or "[]")
            except json.JSONDecodeError:
                sinks = []
            default = run("pactl", "get-default-sink").strip()
            return volume, "MUTED" in out, [(s["name"], s["description"], s["name"] == default) for s in sinks]
        in_background(fetch, self.fill)

    def fill(self, data):
        volume, muted, sinks = data
        self.updating = True
        self.scale.set_value(volume)
        self.updating = False
        self.clear()
        self.add("Unmute" if muted else "Mute", "Enter to toggle", self.toggle_mute)
        for name, description, current in sinks:
            self.add(description, "output", lambda n=name: self.set_sink(n), marked=current)
        self.set_status(f"+ / - change the volume by {VOLUME_STEP}%")
        self.focus_first()

    def toggle_mute(self):
        in_background(lambda: run("wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"),
                      lambda _: (self.bar.refresh(), self.refresh()))

    def set_sink(self, name):
        in_background(lambda: run("pactl", "set-default-sink", name), lambda _: (self.bar.refresh(), self.refresh()))


class PowerPage(Page):
    def __init__(self, bar):
        super().__init__("Power profile", bar)

    def refresh(self):
        def fetch():
            current = run("powerprofilesctl", "get").strip()
            profiles = re.findall(r"^[* ] ([a-z-]+):", run("powerprofilesctl", "list"), re.M)
            return current, profiles, battery()
        in_background(fetch, self.fill)

    def fill(self, data):
        current, profiles, bat = data
        self.clear()
        for name in profiles:
            self.add(name.replace("-", " ").title(), action=lambda n=name: self.set_profile(n), marked=name == current)
        if not profiles:
            self.set_status("Install power-profiles-daemon for power profiles")
        else:
            self.set_status(f"Battery {bat[0]}% ({bat[1].lower()})" if bat else "")
        self.focus_first()

    def set_profile(self, name):
        in_background(lambda: run("powerprofilesctl", "set", name), lambda _: self.refresh())


class SessionPage(Page):
    ACTIONS = [
        ("Lock", "hyprlock"),
        ("Log out", "uwsm stop"),
        ("Suspend", "hyprlock & sleep 1; systemctl suspend"),
        ("Reboot", "systemctl reboot"),
        ("Shut down", "systemctl poweroff"),
    ]

    def __init__(self, bar, app):
        super().__init__("Session", bar)
        self.app = app
        self.interface = Gio.Settings.new("org.gnome.desktop.interface")

    def refresh(self, select=0):
        self.clear()
        for label, command in self.ACTIONS:
            self.add(label, action=lambda c=command: self.run_action(c))
        dark = self.interface.get_string("color-scheme") == "prefer-dark"
        self.add("Dark style", action=lambda: self.theme(len(self.ACTIONS), "toggle"), marked=dark)
        wallpaper = run(str(THEME_SCRIPT), "wallpaper").strip().title()
        self.add("Wallpaper", wallpaper, action=lambda: self.theme(len(self.ACTIONS) + 1, "wallpaper", "next"))
        row = self.list.get_row_at_index(select)
        self.list.select_row(row)
        row.grab_focus()

    def theme(self, row, *args):
        """Run theme.sh (light/dark or next wallpaper) and stay open with the same row selected."""
        in_background(lambda: run(str(THEME_SCRIPT), *args), lambda _: self.refresh(row))

    def run_action(self, command):
        subprocess.Popen(["sh", "-c", command], start_new_session=True)
        self.app.quit()


class Panel(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.bar = Bar()
        self.win = None
        self.idx = 0
        self.was_active = False

    def do_startup(self):
        Gtk.Application.do_startup(self)
        css = Gtk.CssProvider()
        css.load_from_data(CSS)
        Gtk.Settings.get_default().bind_property("gtk-interface-color-scheme", css, "prefers-color-scheme",
                                                 GObject.BindingFlags.SYNC_CREATE)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_USER)
        # Quit cleanly on Ctrl+C / kill too, so do_shutdown clears the highlighted bar icon.
        for signum in (signal.SIGINT, signal.SIGTERM):
            unix_signal_add(GLib.PRIORITY_DEFAULT, signum, lambda: self.quit() or GLib.SOURCE_REMOVE)

    def do_shutdown(self):
        self.bar.clear_tab()
        Gtk.Application.do_shutdown(self)

    def do_command_line(self, command_line):
        names = [name for name, _title in TABS]
        args = command_line.get_arguments()[1:]
        name = args[0] if args else names[0]
        if name not in names:
            command_line.printerr_literal(f"usage: panel.py [{'|'.join(names)}]\n")
            return 2
        tab = names.index(name)
        if self.win is None:
            self.build()
            self.select(tab, animate=False)
            self.win.present()
        elif tab == self.idx:
            self.quit()
        else:
            self.select(tab)
        return 0

    def build(self):
        self.win = Gtk.ApplicationWindow(application=self, decorated=False, resizable=False, title="Control panel")
        self.win.add_css_class("panel")
        self.win.connect("notify::is-active", self.on_active_changed)

        self.pages = [NotificationsPage(self.bar, self), WifiPage(self.bar), BluetoothPage(self.bar), VolumePage(self.bar), PowerPage(self.bar),
                      SessionPage(self.bar, self)]
        self.stack = Gtk.Stack(transition_duration=180)
        self.stack.set_size_request(WIDTH, BODY_HEIGHT)
        for (name, _title), page in zip(TABS, self.pages):
            self.stack.add_named(page, name)
        self.stack.add_css_class("card")
        self.win.set_child(self.stack)

        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self.on_key)
        self.win.add_controller(keys)

    def select(self, tab, animate=True):
        if not animate:
            transition = Gtk.StackTransitionType.NONE
        elif tab > self.idx:
            transition = Gtk.StackTransitionType.SLIDE_LEFT
        else:
            transition = Gtk.StackTransitionType.SLIDE_RIGHT
        self.idx = tab
        self.stack.set_transition_type(transition)
        self.stack.set_visible_child_name(TABS[tab][0])
        self.pages[tab].refresh()
        self.bar.show_tab(TABS[tab][0])

    def on_active_changed(self, win, _param):
        # Close when focus moves elsewhere, but only after the window has had focus once.
        if win.is_active():
            self.was_active = True
        elif self.was_active:
            self.quit()

    def on_key(self, _controller, keyval, _keycode, _state):
        key = Gdk.keyval_name(keyval)
        page = self.pages[self.idx]
        typing = isinstance(self.win.get_focus(), Gtk.Editable)
        if key == "Escape":
            if typing and isinstance(page, WifiPage):
                page.cancel_password()
            else:
                self.quit()
            return True
        if typing:
            return False
        if key in ("Left", "Right"):
            self.select((self.idx + (1 if key == "Right" else -1)) % len(TABS))
            return True
        if isinstance(page, NotificationsPage) and key in ("Delete", "KP_Delete", "BackSpace"):
            page.dismiss_selected()
            return True
        if isinstance(page, VolumePage) and key in ("plus", "equal", "KP_Add", "minus", "KP_Subtract"):
            page.step(-VOLUME_STEP if key in ("minus", "KP_Subtract") else VOLUME_STEP)
            return True
        return False


if __name__ == "__main__":
    sys.exit(Panel().run(sys.argv))
