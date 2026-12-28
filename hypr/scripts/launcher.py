#!/usr/bin/env python3
"""App launcher (Super+Space) and dmenu-style picker, in the same Adwaita card style as panel.py.

Usage: launcher.sh                     search and start an installed app; pressing it again closes it
       launcher.py --daemon              start the resident launcher (exec-once), hidden
       launcher.py --dmenu [--prompt P]  pick a line from stdin and print it (exit status 1 if cancelled)

The launcher stays resident with its window already built, so showing it is instant: launcher.sh writes
`toggle` to a FIFO, and without a resident process it just starts one. Python start-up and building the list
would otherwise be a visible delay. The dmenu mode is a separate short-lived process.

Type to filter (prefix, word, substring and fuzzy matches; apps you start often rank higher), Up/Down or
Ctrl+N/P to move, Enter to choose, Esc or clicking elsewhere to close. Quick answers (lookups.py) appear as the
first row and Enter copies them: maths (12*7, sqrt(2)*pi), times (time in tokyo), currency (100 usd to cad),
weather (weather toronto) and stocks (stock aapl, $shop.to). Apps are started through
`uwsm app` when the session runs under uwsm. Needs python-gobject and gtk4. It's a normal window so Hyprland
can give it a shadow; the rule for class dev.jasper.launcher places it.
"""
import json
import math
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib, GObject, Gtk, Pango  # noqa: E402

import lookups  # noqa: E402

try:  # GLib 2.86+ moved DesktopAppInfo into GioUnix
    gi.require_version("GioUnix", "2.0")
    from gi.repository.GioUnix import DesktopAppInfo
except (ImportError, ValueError):
    DesktopAppInfo = Gio.DesktopAppInfo

APP_ID = "dev.jasper.launcher"
FIFO = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / APP_ID / "commands"
HISTORY = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / APP_ID / "history.json"
WIDTH, VISIBLE_ROWS = 560, 8
MAX_RESULTS = 200
LOOKUP_DELAY_MS = 350  # wait for a pause in typing before going online

# Adwaita colours, matching panel.py. The provider follows the GNOME color-scheme, so the dark block applies
# live when hypr/scripts/theme.sh switches it.
CSS = b"""
window.launcher { background: transparent; }
.card {
  background: #ffffff;
  border-radius: 12px;
  padding: 10px;
  color: rgba(0, 0, 6, 0.8);
  font-family: "MesloLGM Nerd Font Mono";
  font-size: 14px;
}
entry {
  background: rgba(0, 0, 6, 0.06); color: inherit; border-radius: 10px; padding: 8px 10px; margin-bottom: 8px;
  outline: 2px solid transparent; outline-offset: -2px; font-size: 16px;
}
entry:focus-within { outline-color: rgba(53, 132, 228, 0.5); }
entry image { opacity: 0.55; margin-right: 6px; }
scrolledwindow, list, row { background: transparent; }
row { padding: 6px 10px; border-radius: 8px; }
row:hover { background: color-mix(in srgb, currentColor 4%, transparent); }
row:selected { background: rgba(53, 132, 228, 0.25); }
row:focus { outline: none; }
.sub { opacity: 0.55; font-size: 12px; }
.empty { opacity: 0.55; padding: 12px; }
@media (prefers-color-scheme: dark) {
  .card { background: #36363a; color: #ffffff; }
  entry { background: rgba(255, 255, 255, 0.1); }
}
"""


def match_score(query, text, fuzzy=True):
    """How well text matches query (both lowercase): prefix > word start > substring > in-order letters."""
    if not query:
        return 1.0
    if text.startswith(query):
        return 4.0
    pos = text.find(query)
    if pos > 0:
        return 3.0 if not text[pos - 1].isalnum() else 2.0
    if not fuzzy:
        return 0.0
    # Fuzzy: every query letter in order, spread over at most three times the query's length; tighter matches
    # score higher (up to just under 1).
    first = last = -1
    for ch in query:
        last = text.find(ch, last + 1)
        if last < 0:
            return 0.0
        if first < 0:
            first = last
    span = last - first + 1
    return len(query) / span if span <= 3 * len(query) else 0.0


class Item:
    def __init__(self, title, sub="", icon=None, terms=(), key=None, app=None):
        self.title, self.sub, self.icon, self.app = title, sub, icon, app
        self.key = key or title
        self.terms = [t.lower() for t in (title, *terms) if t]

    def score(self, query):
        # The title counts fully and may match fuzzily; other terms (generic name, command, keywords) count a
        # bit less and need a real substring, otherwise they drag in lots of loosely related apps.
        return max((match_score(query, t, i == 0) * (1.0 if i == 0 else 0.7) for i, t in enumerate(self.terms)),
                   default=0)


def installed_apps():
    items, seen = [], set()
    for info in Gio.AppInfo.get_all():
        app_id = info.get_id()
        if not info.should_show() or app_id in seen:
            continue
        seen.add(app_id)
        desktop = isinstance(info, DesktopAppInfo)
        generic = info.get_generic_name() if desktop else None
        keywords = info.get_keywords() if desktop else []
        exe = os.path.basename(info.get_executable() or "")
        items.append(Item(info.get_display_name() or info.get_name(), info.get_description() or generic or "",
                          info.get_icon(), (generic, exe, *keywords), app_id, info))
    return items


def load_history():
    try:
        return json.loads(HISTORY.read_text())
    except (OSError, ValueError):
        return {}


def launch(info):
    app_id = info.get_id()
    history = load_history()
    history[app_id] = history.get(app_id, 0) + 1
    HISTORY.parent.mkdir(parents=True, exist_ok=True)
    HISTORY.write_text(json.dumps(history))
    if shutil.which("uwsm") and subprocess.run(["uwsm", "check", "is-active"], capture_output=True).returncode == 0:
        subprocess.Popen(["uwsm", "app", "--", app_id], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        info.launch([], Gdk.Display.get_default().get_app_launch_context())


class Launcher(Gtk.Application):
    def __init__(self, dmenu=False, prompt="", daemon=False):
        flags = Gio.ApplicationFlags.NON_UNIQUE if dmenu else Gio.ApplicationFlags.DEFAULT_FLAGS
        super().__init__(application_id=APP_ID, flags=flags)
        self.dmenu, self.prompt = dmenu, prompt
        self.start_hidden = daemon
        self.win = None
        self.was_active = False
        self.status = 1  # exit status in dmenu mode: 0 once a line was chosen
        self.answers = {}  # Pending.key -> Answer, for online lookups that have finished
        self.waiting = set()  # Pending.keys being fetched
        self.lookup_timer = 0

    def do_startup(self):
        Gtk.Application.do_startup(self)
        css = Gtk.CssProvider()
        css.load_from_data(CSS)
        Gtk.Settings.get_default().bind_property("gtk-interface-color-scheme", css, "prefers-color-scheme",
                                                 GObject.BindingFlags.SYNC_CREATE)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_USER)
        if not self.dmenu:
            self.hold()  # stay resident between uses
            self.app_monitor = Gio.AppInfoMonitor.get()
            self.app_monitor.connect("changed", self.on_apps_changed)
            self.items = installed_apps()
            self.history = load_history()
            self.build()
            self.update()
            FIFO.parent.mkdir(parents=True, exist_ok=True)
            FIFO.unlink(missing_ok=True)
            os.mkfifo(FIFO, 0o600)
            self.fifo_fd = os.open(FIFO, os.O_RDWR | os.O_NONBLOCK)  # read-write, so it never sees EOF
            GLib.io_add_watch(self.fifo_fd, GLib.PRIORITY_DEFAULT, GLib.IOCondition.IN, self.on_fifo)

    def do_shutdown(self):
        if not self.dmenu:
            FIFO.unlink(missing_ok=True)
        Gtk.Application.do_shutdown(self)

    def on_fifo(self, fd, _condition):
        if b"toggle" in os.read(fd, 256):
            self.toggle()
        return GLib.SOURCE_CONTINUE

    def do_activate(self):
        if not self.dmenu:
            if self.start_hidden:
                self.start_hidden = False
            else:
                self.toggle()
            return
        lines = [line.rstrip("\n") for line in sys.stdin]
        self.items = [Item(line.replace("\t", "  "), key=line) for line in lines if line]
        self.history = {}
        self.build()
        self.update()
        self.win.present()

    def toggle(self):
        if self.win.get_visible():
            self.dismiss()
        else:
            self.was_active = False
            self.win.present()

    def dismiss(self):
        """Close: the dmenu picker exits, the resident launcher hides and gets ready for next time."""
        if self.dmenu:
            self.quit()
            return
        self.win.set_visible(False)
        GLib.idle_add(self.reset)

    def on_apps_changed(self, _monitor):
        self.items = installed_apps()
        self.update()

    def reset(self):
        """Back to the empty search with fresh usage counts, off screen, so the next show costs nothing."""
        if self.win.get_visible():
            return GLib.SOURCE_REMOVE
        if self.lookup_timer:
            GLib.source_remove(self.lookup_timer)
            self.lookup_timer = 0
        self.history = load_history()
        self.entry.set_text("")
        self.update()
        return GLib.SOURCE_REMOVE

    def build(self):
        self.win = Gtk.ApplicationWindow(application=self, decorated=False, resizable=False,
                                         title=self.prompt or "Launcher")
        self.win.add_css_class("launcher")
        self.win.connect("notify::is-active", self.on_active_changed)

        self.entry = Gtk.SearchEntry(placeholder_text=self.prompt or "Search apps")
        self.entry.connect("search-changed", lambda _e: self.update())
        self.entry.connect("activate", lambda _e: self.choose(self.list.get_selected_row()))
        self.entry.connect("stop-search", lambda _e: self.dismiss())

        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.BROWSE, can_focus=False)
        self.list.connect("row-activated", lambda _l, row: self.choose(row))
        self.empty = Gtk.Label(label="No matches", css_classes=["empty"])
        self.list.set_placeholder(self.empty)
        self.scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, child=self.list)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["card"])
        box.append(self.entry)
        box.append(self.scroll)
        self.win.set_child(box)

        # Fixed size, so the window doesn't jump around while the list shrinks and grows.
        row_height = 52 if not self.dmenu else 34
        self.scroll.set_size_request(WIDTH, row_height * VISIBLE_ROWS)

        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self.on_key)
        self.win.add_controller(keys)

    def update(self):
        query = self.entry.get_text().strip().lower()
        ranked = []
        for item in self.items:
            score = item.score(query)
            if score > 0:
                # Usage counts break ties and lift frequent apps, without beating a clearly better match.
                ranked.append((score + 0.3 * math.log1p(self.history.get(item.key, 0)), item))
        if not query and not self.dmenu:
            ranked.sort(key=lambda r: (-r[0], r[1].title.lower()))
        else:
            ranked.sort(key=lambda r: -r[0])  # stable: dmenu input order is kept among equal scores

        self.list.remove_all()
        answer = self.quick_answer(query)
        if answer is not None:
            row = self.make_row(Item(answer.title, answer.sub, key=answer.copy, icon=Gio.ThemedIcon.new(answer.icon)))
            row.set_tooltip_text(answer.source or None)
            self.list.append(row)
        for _score, item in ranked[:MAX_RESULTS]:
            self.list.append(self.make_row(item))
        self.move(0, absolute=True)

    def quick_answer(self, query):
        """The Answer for the quick-answer row, if any. Online lookups show a placeholder and are fetched once
        typing pauses; update() runs again when they finish."""
        if self.dmenu or not query:
            return None
        found = lookups.lookup(query)
        if not isinstance(found, lookups.Pending):
            return found
        if found.key in self.answers:
            return self.answers[found.key]
        if found.key not in self.waiting:
            if self.lookup_timer:
                GLib.source_remove(self.lookup_timer)
            self.lookup_timer = GLib.timeout_add(LOOKUP_DELAY_MS, self.start_lookup, found)
        return lookups.Answer(found.title, "", found.icon, "")

    def start_lookup(self, pending):
        self.lookup_timer = 0
        self.waiting.add(pending.key)

        def work():
            try:
                answer = pending.fetch()
            except lookups.LookupFailed as err:
                answer = lookups.Answer(str(err), "", "dialog-warning-symbolic", "")
            except Exception as err:  # an unexpected reply shouldn't take the launcher down
                answer = lookups.Answer("Lookup failed", str(err), "dialog-warning-symbolic", "")
            GLib.idle_add(self.finish_lookup, pending, answer)

        threading.Thread(target=work, daemon=True).start()
        return GLib.SOURCE_REMOVE

    def finish_lookup(self, pending, answer):
        self.waiting.discard(pending.key)
        self.answers[pending.key] = answer
        found = lookups.lookup(self.entry.get_text().strip().lower())
        if isinstance(found, lookups.Pending) and found.key == pending.key:  # still what's typed
            self.update()
        return GLib.SOURCE_REMOVE

    def make_row(self, item):
        row = Gtk.ListBoxRow()
        row.item = item
        box = Gtk.Box(spacing=12)
        if item.app is not None or item.icon is not None:
            icon = Gtk.Image(pixel_size=32)
            if item.icon is not None:
                icon.set_from_gicon(item.icon)
            else:
                icon.set_from_icon_name("application-x-executable")
            box.append(icon)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER)
        text.append(Gtk.Label(label=item.title, xalign=0, ellipsize=Pango.EllipsizeMode.END))
        if item.sub:
            text.append(Gtk.Label(label=item.sub, xalign=0, ellipsize=Pango.EllipsizeMode.END, css_classes=["sub"]))
        box.append(text)
        row.set_child(box)
        return row

    def move(self, step, absolute=False):
        current = self.list.get_selected_row()
        index = step if absolute or current is None else current.get_index() + step
        count = len(list(self.list))
        if count == 0:
            return
        row = self.list.get_row_at_index(max(0, min(count - 1, index)))
        self.list.select_row(row)
        # Keep the selected row in view (ListBox only scrolls for focused rows, and focus stays in the entry).
        ok, bounds = row.compute_bounds(self.list)
        if ok:
            adj = self.scroll.get_vadjustment()
            top, bottom = bounds.get_y(), bounds.get_y() + bounds.get_height()
            if top < adj.get_value():
                adj.set_value(top)
            elif bottom > adj.get_value() + adj.get_page_size():
                adj.set_value(bottom - adj.get_page_size())

    def choose(self, row):
        if row is None:
            return
        if self.dmenu:
            print(row.item.key, flush=True)
            self.status = 0
        elif row.item.app is None:  # quick answer
            if not row.item.key:  # placeholder or error: nothing to copy
                return
            subprocess.run(["wl-copy", "--", row.item.key])
        else:
            launch(row.item.app)
        self.dismiss()

    def on_active_changed(self, win, _param):
        # Close when focus moves elsewhere, but only after the window has had focus once.
        if win.is_active():
            self.was_active = True
        elif self.was_active:
            self.dismiss()

    def on_key(self, _controller, keyval, _keycode, state):
        key = Gdk.keyval_name(keyval)
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        if key == "Escape":
            self.dismiss()
        elif key in ("Down", "Tab") or (ctrl and key == "n"):
            self.move(1)
        elif key in ("Up", "ISO_Left_Tab") or (ctrl and key == "p"):
            self.move(-1)
        elif key in ("Page_Down", "Page_Up"):
            self.move(VISIBLE_ROWS if key == "Page_Down" else -VISIBLE_ROWS)
        else:
            return False
        return True


def main(argv):
    dmenu, prompt, daemon = False, "", False
    args = iter(argv[1:])
    for arg in args:
        if arg == "--dmenu":
            dmenu = True
        elif arg == "--daemon":
            daemon = True
        elif arg == "--prompt":
            prompt = next(args, "")
        else:
            print("usage: launcher.py [--daemon | --dmenu [--prompt TEXT]]", file=sys.stderr)
            return 2
    app = Launcher(dmenu, prompt, daemon)
    app.run([argv[0]])
    return app.status if dmenu else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
