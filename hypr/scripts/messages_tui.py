#!/usr/bin/env python3
"""Messages in a terminal: a front end for the Messages service (messages_service.py) like the window
(messages.py), with the same conversations. It starts the service if it isn't running.

  List:     Up/Down or j/k choose, Enter/Tab/Right write, n new message, r retry, x delete unsent,
            < > resize the list, PgUp/PgDn scroll, s start the service if it stopped, q quit
  Writing:  Enter send, Esc/Tab back to the list, :code: emoji (Up/Down choose, Tab/Enter take), Ctrl+U clear
"""
import contextlib
import ctypes
import curses
import json
import locale
import os
import re
import signal
import sys
from datetime import date, datetime
from pathlib import Path

from gi.repository import GLib

try:  # GLib 2.80 moved the Unix sources; the old names print warnings over the screen
    from gi.repository import GLibUnix
except ImportError:
    GLibUnix = None

import emoji_codes
from messages_core import (APP_ID, Client, body, clean_number, conversation_key, day_title, format_number,
                           group, loose, short_time, show_time, status_label, write_private)

STATE = Path(GLib.get_user_cache_dir()) / APP_ID / "tui.json"
MIN_SIDE, MAX_SIDE = 18, 60

_libc = ctypes.CDLL(None)
_libc.wcwidth.argtypes = [ctypes.c_wchar]
_libc.wcwidth.restype = ctypes.c_int


def cells(ch):
    return max(_libc.wcwidth(ch), 0)


def width(text):
    return sum(cells(c) for c in text)


def fit(text, room):
    """The longest start of text that fits in room cells."""
    used = 0
    for i, ch in enumerate(text):
        used += cells(ch)
        if used > room:
            return text[:i]
    return text


def printable(text):
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", text.replace("\t", "    "))


def wrap(text, room):
    lines = []
    for paragraph in printable(text).split("\n"):
        line = ""
        for token in re.findall(r"\S+|\s+", paragraph):
            if width(line + token) <= room:
                line += token
                continue
            if line.strip():
                lines.append(line.rstrip())
            line = "" if token.isspace() else token
            while width(line) > room:
                part = fit(line, room) or line[0]
                lines.append(part)
                line = line[len(part):]
        lines.append(line.rstrip())
    return lines


class Tui:
    def __init__(self, screen):
        self.screen = screen
        self.loop = GLib.MainLoop()
        self.client = Client(self.queue_reload, self.on_presence)
        self.data = {"state": "disconnected", "phone": None, "messages": []}
        self.conversations = []
        self.current = None  # key of the shown conversation
        self.draft_address = None  # a new number without a conversation yet
        self.focus = "list"  # or "compose" or "number"
        self.text, self.cursor = "", 0
        self.number = ""
        self.matches, self.match = [], 0
        self.dismissed = None
        self.scroll = 0  # lines up from the newest
        self.notice = ""
        self.reload_queued = False
        self.focused = True  # the terminal reports changes (focus_reporting); it was just started, so assume so
        self.viewing = None  # what the service was last told is in view
        try:
            self.side = int(json.loads(STATE.read_text())["side"])
        except (OSError, ValueError, KeyError, TypeError):
            self.side = 32

    # Data

    def on_presence(self, present):
        if present:
            self.viewing = None  # a restarted service doesn't know
            self.queue_reload()
        else:
            self.data["state"] = "gone"
            self.draw()

    def queue_reload(self):
        if not self.reload_queued:
            self.reload_queued = True
            GLib.timeout_add(50, self.reload)

    def reload(self):
        self.reload_queued = False
        data, error = self.client.snapshot()
        if data:
            self.data = data
            self.conversations = group(data["messages"])
            if self.current is None and self.conversations and not self.draft_address:
                self.current = self.conversations[0].key
            self.mark_read()
        elif error:
            self.notice = error
        self.draw()
        return GLib.SOURCE_REMOVE

    def conversation(self):
        return next((c for c in self.conversations if c.key == self.current), None)

    def mark_read(self):
        """Tell the service what is in view while the terminal has focus: read now, no notifications for it."""
        c = self.conversation() if self.focused else None
        key = c.key if c else self.current if self.focused and self.current else ""
        if key != self.viewing and self.data["state"] != "gone":
            self.viewing = key
            self.client.call("Viewing", "(s)", key)
        if c and c.unread():
            self.client.call("MarkRead", "(s)", c.key)

    def connected(self):
        return self.data["state"] == "connected"

    # Drawing

    def put(self, y, x, text, room, attr=0):
        text = fit(printable(text), max(room, 0))
        with contextlib.suppress(curses.error):  # writing the bottom-right cell raises after drawing it
            self.screen.addstr(y, x, text, attr)

    def draw(self):
        screen = self.screen
        screen.erase()
        rows, cols = screen.getmaxyx()
        if rows < 6 or cols < 40:
            self.put(0, 0, "Messages: make the terminal bigger", cols)
            screen.refresh()
            return
        side = max(MIN_SIDE, min(self.side, MAX_SIDE, cols - 30))
        right, room = side + 1, cols - side - 1
        self.draw_header(side, right, room)
        for y in range(1, rows - 1):
            self.put(y, side, "│", 1, curses.A_DIM)
        self.draw_list(side, rows - 3)
        self.draw_thread(right, room, rows - 4)
        self.draw_bottom(side, right, room, rows)
        screen.refresh()

    def draw_header(self, side, right, room):
        state = self.data["state"]
        phone = self.data.get("phone") or "phone"
        status = {"connected": phone, "connecting": f"connecting to {phone}…", "unpaired": "no phone paired",
                  "gone": "service not running (s starts it)"}.get(state, f"{phone} not connected")
        self.put(0, 1, "Messages", side - 1, curses.A_BOLD)
        self.put(0, 10, status, side - 11, curses.A_DIM if state == "connected" else self.colors["warn"])
        c = self.conversation()
        address = c.address if c else self.draft_address
        if address:
            title = c.title if c else format_number(address)
            self.put(0, right + 1, title, room - 2, curses.A_BOLD)
            if title != format_number(address):
                self.put(0, right + 2 + width(title), format_number(address), room - 3 - width(title),
                         curses.A_DIM)
        self.put(1, 0, "─" * side, side, curses.A_DIM)
        self.put(1, side, "┼" + "─" * room, room + 1, curses.A_DIM)

    def draw_list(self, side, height):
        if not self.conversations:
            self.put(3, 2, "No messages yet", side - 3, curses.A_DIM)
            return
        index = next((i for i, c in enumerate(self.conversations) if c.key == self.current), 0)
        per = 2
        first = max(0, index - height // per + 1)
        y = 2
        for c in self.conversations[first:]:
            if y + 1 >= 2 + height:
                break
            selected = c.key == self.current
            unread = bool(c.unread())
            attr = self.colors["selected"] if selected else 0
            if selected:
                for row in (y, y + 1):
                    self.put(row, 0, " " * side, side, attr)
            when = short_time(c.last["time"])
            self.put(y, 1, ("● " if unread else "") + c.title, side - width(when) - 3,
                     attr | curses.A_BOLD | (self.colors["accent"] if unread and not selected else 0))
            self.put(y, side - width(when) - 1, when, width(when), attr | curses.A_DIM)
            last = c.last
            prefix = "" if last["incoming"] else ("Not sent: " if last.get("status") == "failed" else "You: ")
            self.put(y + 1, 1, prefix + loose(body(last)), side - 2,
                     attr | (curses.A_BOLD if unread else curses.A_DIM))
            y += per

    def thread_lines(self, room):
        """(indent, text, attr) for every line of the shown conversation, oldest first."""
        c = self.conversation()
        if not c:
            return []
        lines = []
        bubble = max(16, min(room - 6, room * 3 // 4))
        delivered = c.last_delivered()
        messages = c.messages
        for i, m in enumerate(messages):
            day = date.fromtimestamp(m["time"])
            if i == 0 or day != date.fromtimestamp(messages[i - 1]["time"]):
                title = day_title(day)
                lines += [(None, "", 0), ((room - width(title)) // 2, title, curses.A_BOLD | curses.A_DIM)]
            text = m["text"] or ("Picture message — open it on your phone" if m.get("mms") else "")
            wrapped = wrap(text, bubble - 2)
            inner = max(width(line) for line in wrapped)
            if m["incoming"]:
                attr, indent = self.colors["in"], 1
            else:
                attr = self.colors["failed" if m.get("status") == "failed" else "out"]
                if m.get("status") in ("queued", "sending"):
                    attr |= curses.A_DIM
                indent = room - inner - 3
            for line in wrapped:
                lines.append((indent, " " + line + " " * (inner - width(line) + 1), attr))
            following = messages[i + 1] if i + 1 < len(messages) else None
            status = status_label(m, self.connected())
            if status or m is delivered or show_time(m, following):
                clock = datetime.fromtimestamp(m["time"]).strftime("%H:%M")
                meta = status or (f"Delivered · {clock}" if m is delivered else clock)
                if m.get("status") == "failed":
                    meta += "  (r retry, x delete)"
                elif m.get("status") == "queued":
                    meta += "  (x delete)"
                lines.append((1 if m["incoming"] else room - width(meta) - 2, meta,
                              curses.A_DIM | (self.colors["warn"] if m.get("status") == "failed" else 0)))
        return lines

    def draw_thread(self, right, room, height):
        lines = self.thread_lines(room)
        if not lines:
            message = "Write the first message below" if self.draft_address else "No conversation selected"
            self.put(3, right + (room - len(message)) // 2, message, room, curses.A_DIM)
            return
        self.scroll = max(0, min(self.scroll, len(lines) - height))
        end = len(lines) - self.scroll
        for y, (indent, text, attr) in enumerate(lines[max(0, end - height):end], start=2):
            if indent is not None:
                self.put(y, right + max(indent, 0), text, room - max(indent, 0), attr)
        if self.scroll:
            self.put(2, right + room - 12, f" ↑ {self.scroll} more ", 12, curses.A_REVERSE)

    def draw_bottom(self, side, right, room, rows):
        hints = {"list": ["⏎ write", "n new", "r retry", "x delete", "<> resize", "q quit"],
                 "compose": ["⏎ send", "Esc list", ":emoji:", "^U clear"],
                 "number": ["⏎ open", "Esc cancel"]}[self.focus]
        hint = ""
        for item in hints:  # whole hints only, never a cut-off one
            if width(hint + "  " + item) > side - 2:
                break
            hint = f"{hint}  {item}" if hint else item
        self.put(rows - 1, 1, self.notice or hint, side - 1, curses.A_DIM)
        self.put(rows - 2, side, "┼" + "─" * room, room + 1, curses.A_DIM)
        if self.focus == "number":
            label, text, cursor = "To: ", self.number, len(self.number)
        else:
            label, text, cursor = "› ", self.text, self.cursor
            if not text and self.focus != "compose":
                text = "Text message" if self.conversation() or self.draft_address else ""
        prompt_attr = self.colors["accent"] | curses.A_BOLD if self.focus != "list" else curses.A_DIM
        self.put(rows - 1, right, label, room, prompt_attr)
        avail = room - width(label) - 1
        # Keep the cursor in view on long texts
        start = 0
        while width(text[start:cursor]) > avail:
            start += 1
        shown = fit(text[start:], avail)
        self.put(rows - 1, right + width(label), shown,
                 avail, curses.A_DIM if self.focus == "list" and not self.text else 0)
        if self.matches and self.focus == "compose":
            self.draw_matches(right, room, rows)
        if self.focus == "list":
            curses.curs_set(0)
        else:
            curses.curs_set(1)
            self.screen.move(rows - 1, right + width(label) + width(text[start:cursor]))

    def draw_matches(self, right, room, rows):
        box = min(room - 2, 40)
        for i, (code, emoji) in enumerate(reversed(self.matches)):
            index = len(self.matches) - 1 - i
            attr = self.colors["selected"] if index == self.match else curses.A_REVERSE
            line = f" {emoji}  :{code}:"
            self.put(rows - 3 - i, right + 1, line + " " * (box - width(line)), box, attr)

    # Input

    def on_input(self, *_):
        keys = []
        while True:
            try:
                keys.append(self.screen.get_wch())
            except curses.error:
                break
        i = 0
        while i < len(keys):
            if isinstance(keys[i], int) and curses.keyname(keys[i]) in (b"kxIN", b"kxOUT"):  # focus, via terminfo
                self.focused = curses.keyname(keys[i]) == b"kxIN"
                self.mark_read()
                i += 1
                continue
            if keys[i:i + 2] == ["\x1b", "["] and keys[i + 2:i + 3] in (["I"], ["O"]):  # focus in / out
                self.focused = keys[i + 2] == "I"
                self.mark_read()
                i += 3
                continue
            self.notice = ""
            self.handle(keys[i])
            i += 1
        self.draw()
        return GLib.SOURCE_CONTINUE

    def handle(self, key):
        if key == curses.KEY_RESIZE:
            return
        if key in (curses.KEY_PPAGE, curses.KEY_NPAGE):
            page = max(1, self.screen.getmaxyx()[0] - 6)
            self.scroll = max(0, self.scroll + (page if key == curses.KEY_PPAGE else -page))
            return
        {"list": self.list_key, "compose": self.compose_key, "number": self.number_key}[self.focus](key)

    def select(self, step):
        if not self.conversations:
            return
        index = next((i for i, c in enumerate(self.conversations) if c.key == self.current), -1)
        index = max(0, min(len(self.conversations) - 1, index + step))
        self.current, self.draft_address, self.scroll = self.conversations[index].key, None, 0
        self.text, self.cursor = "", 0
        self.mark_read()

    def resize_side(self, step):
        self.side = max(MIN_SIDE, min(MAX_SIDE, self.side + step))
        write_private(STATE, {"side": self.side})

    def unsent(self, statuses):
        c = self.conversation()
        return [m for m in c.messages if m.get("status") in statuses] if c else []

    def list_key(self, key):
        if key in (curses.KEY_UP, "k"):
            self.select(-1)
        elif key in (curses.KEY_DOWN, "j"):
            self.select(1)
        elif key in (curses.KEY_HOME, "g"):
            self.select(-len(self.conversations))
        elif key in (curses.KEY_END, "G"):
            self.select(len(self.conversations))
        elif key in ("\n", "\r", curses.KEY_ENTER, "\t", curses.KEY_RIGHT, "l", "i"):
            if self.conversation() or self.draft_address:
                self.focus = "compose"
                self.mark_read()
        elif key in ("n", "\x0e"):
            self.focus, self.number = "number", ""
        elif key == "<":
            self.resize_side(-2)
        elif key == ">":
            self.resize_side(2)
        elif key == "r":
            failed = self.unsent(("failed",))
            for m in failed:  # oldest first, so they still go out in order
                self.client.call("Retry", "(s)", m["id"])
            self.notice = f"Retrying {len(failed)}" if failed else "Nothing to retry"
        elif key == "x":
            unsent = self.unsent(("failed", "queued"))
            if unsent:
                self.client.call("Delete", "(s)", unsent[-1]["id"])
                self.notice = "Deleted the last unsent message"
            else:
                self.notice = "Nothing unsent to delete"
        elif key == "s" and self.data["state"] == "gone":
            self.notice = "Starting the service…" if self.client.start() else "The service won't start"
        elif key in ("q", "\x11"):
            self.loop.quit()

    def number_key(self, key):
        if key in ("\n", "\r", curses.KEY_ENTER):
            number = clean_number(self.number)
            if number:
                key_ = conversation_key(number)
                existing = next((c for c in self.conversations if c.key == key_), None)
                self.current = key_
                self.draft_address = None if existing else number
                self.focus, self.text, self.cursor, self.scroll = "compose", "", 0, 0
        elif key == "\x1b":
            self.focus = "list"
        elif key in (curses.KEY_BACKSPACE, "\x7f", "\b"):
            self.number = self.number[:-1]
        elif isinstance(key, str) and (key.isdigit() or key in "+-() "):
            self.number += key

    def compose_key(self, key):
        if self.matches and key in (curses.KEY_UP, curses.KEY_DOWN):
            self.match = (self.match + (-1 if key == curses.KEY_UP else 1)) % len(self.matches)
            return
        if self.matches and key in ("\t", "\n", "\r", curses.KEY_ENTER):
            self.pick(self.matches[self.match][1])
            return
        if key == "\x1b":
            if self.matches:
                self.dismissed = emoji_codes.typing(self.text[:self.cursor])
                self.matches = []
            else:
                self.focus = "list"
            return
        if key == "\t":
            self.focus = "list"
        elif key in ("\n", "\r", curses.KEY_ENTER):
            self.send()
        elif key in (curses.KEY_BACKSPACE, "\x7f", "\b"):
            if self.cursor:
                self.text = self.text[:self.cursor - 1] + self.text[self.cursor:]
                self.cursor -= 1
        elif key == curses.KEY_DC:
            self.text = self.text[:self.cursor] + self.text[self.cursor + 1:]
        elif key == curses.KEY_LEFT:
            self.cursor = max(0, self.cursor - 1)
        elif key == curses.KEY_RIGHT:
            self.cursor = min(len(self.text), self.cursor + 1)
        elif key in (curses.KEY_HOME, "\x01"):
            self.cursor = 0
        elif key in (curses.KEY_END, "\x05"):
            self.cursor = len(self.text)
        elif key == "\x15":
            self.text, self.cursor = "", 0
        elif isinstance(key, str) and key.isprintable():
            self.text = self.text[:self.cursor] + key + self.text[self.cursor:]
            self.cursor += len(key)
        self.update_matches()

    def update_matches(self):
        before = self.text[:self.cursor]
        if done := emoji_codes.finished(before):
            self.replace(done[0], done[1])
            return
        query = emoji_codes.typing(before)
        if query != self.dismissed:
            self.dismissed = None
        self.matches = emoji_codes.complete(query, 6) if query and query != self.dismissed else []
        self.match = 0

    def replace(self, start, emoji):
        self.text = self.text[:start] + emoji + self.text[self.cursor:]
        self.cursor = start + len(emoji)
        self.matches = []

    def pick(self, emoji):
        before = self.text[:self.cursor]
        self.replace(len(before) - len(emoji_codes.typing(before) or "") - 1, emoji)

    def send(self):
        text = emoji_codes.replace_codes(self.text.strip())
        c = self.conversation()
        address = c.address if c else self.draft_address
        if not text or not address:
            return
        _result, error = self.client.call("Send", "(ss)", address, text)
        if error:
            self.notice = error
            return
        self.text, self.cursor, self.scroll = "", 0, 0
        if not self.connected():
            self.notice = "Queued: it goes out when the phone is back"

    # Running

    def on_resize(self):
        size = os.get_terminal_size(sys.__stdout__.fileno())
        curses.resizeterm(size.lines, size.columns)
        self.draw()
        return GLib.SOURCE_CONTINUE

    def run(self):
        curses.use_default_colors()
        curses.set_escdelay(25)
        self.screen.nodelay(True)
        self.screen.keypad(True)
        self.colors = self.make_colors()
        self.put(0, 1, "Starting Messages…", 40)
        self.screen.refresh()
        if not self.client.start():
            raise SystemExit("Messages: couldn't start messages_service.py")
        fd_add = GLibUnix.fd_add_full if GLibUnix else GLib.unix_fd_add_full
        signal_add = GLibUnix.signal_add if GLibUnix else GLib.unix_signal_add
        fd_add(GLib.PRIORITY_DEFAULT, sys.stdin.fileno(), GLib.IOCondition.IN, self.on_input)
        signal_add(GLib.PRIORITY_DEFAULT, signal.SIGWINCH, self.on_resize)
        signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, lambda: self.loop.quit() or GLib.SOURCE_REMOVE)
        signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, lambda: self.loop.quit() or GLib.SOURCE_REMOVE)
        self.reload()
        self.loop.run()

    def make_colors(self):
        """Blue like the desktop's accent; incoming bubbles inverted, readable on light and dark themes."""
        pairs = {"accent": (curses.COLOR_BLUE, -1), "warn": (curses.COLOR_RED, -1),
                 "out": (curses.COLOR_WHITE, curses.COLOR_BLUE), "failed": (curses.COLOR_WHITE, curses.COLOR_RED),
                 "selected": (curses.COLOR_WHITE, curses.COLOR_BLUE)}
        colors = {}
        for n, (name, (fg, bg)) in enumerate(pairs.items(), start=1):
            if curses.has_colors():
                curses.init_pair(n, fg, bg)
                colors[name] = curses.color_pair(n)
            else:
                colors[name] = curses.A_REVERSE if bg != -1 else curses.A_BOLD
        colors["in"] = curses.A_REVERSE  # the terminal's own colours swapped: readable on light and dark themes
        return colors


@contextlib.contextmanager
def focus_reporting():
    """Have the terminal send ESC [ I / ESC [ O when it gains or loses focus."""
    sys.__stdout__.write("\x1b[?1004h")
    sys.__stdout__.flush()
    try:
        yield
    finally:
        sys.__stdout__.write("\x1b[?1004l")
        sys.__stdout__.flush()


def main(screen):
    with focus_reporting():
        Tui(screen).run()


if __name__ == "__main__":
    locale.setlocale(locale.LC_ALL, "")
    curses.wrapper(main)
