#!/usr/bin/env python3
"""Messages in a terminal: a front end for the Messages service (messages_service.py) like the window
(messages.py), with the same conversations. It starts the service if it isn't running. It shows one
screen at a time: the list of conversations, or one conversation with the text field.

  List:          Up/Down or j/k choose, PgUp/PgDn page, Right/Enter open, n new message, p pin or unpin,
                 r retry, x delete unsent, s start the service if it stopped, q quit
  Conversation:  Enter send, Up/Down/PgUp/PgDn scroll, Left at the start of the text or Esc back to the list
                 (unsent text stays as a draft), :code: emoji (Up/Down choose, Tab/Enter take), Ctrl+U clear,
                 Ctrl+R retry, Ctrl+X delete unsent
"""
import contextlib
import ctypes
import curses
import functools
import json
import locale
import os
import re
import signal
import sys
from datetime import date, datetime
from pathlib import Path

from gi.repository import Gio, GLib

try:  # GLib 2.80 moved the Unix sources; the old names print warnings over the screen
    from gi.repository import GLibUnix
except ImportError:
    GLibUnix = None

import emoji_codes
from messages_core import (APP_ID, Client, body, clean_number, conversation_key, day_title, format_number,
                           group, loose, short_time, show_time, status_label, write_private)

STATE = Path(GLib.get_user_cache_dir()) / APP_ID / "tui.json"
# libadwaita's accent colours (AdwAccentColor), picked in GNOME's org.gnome.desktop.interface accent-color
ACCENTS = {"blue": "#3584e4", "teal": "#2190a4", "green": "#3a944a", "yellow": "#c88800", "orange": "#ed5b00",
           "red": "#e62d42", "pink": "#d56199", "purple": "#9141ac", "slate": "#6f8396"}
# Palette entries redefined as the accent and white while the TUI runs; the terminal gets its own back on exit
ACCENT_SLOT, WHITE_SLOT = 200, 201

_libc = ctypes.CDLL(None)
_libc.wcwidth.argtypes = [ctypes.c_wchar]
_libc.wcwidth.restype = ctypes.c_int


@functools.lru_cache(maxsize=4096)
def cells(ch):
    return max(_libc.wcwidth(ch), 0)


def width(text):
    if text.isascii() and text.isprintable():
        return len(text)
    return sum(map(cells, text))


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
        line, used = "", 0
        for token in re.findall(r"\S+|\s+", paragraph):
            size = width(token)
            if used + size <= room:
                line, used = line + token, used + size
                continue
            if line.strip():
                lines.append(line.rstrip())
            line = "" if token.isspace() else token
            while width(line) > room:
                part = fit(line, room) or line[0]
                lines.append(part)
                line = line[len(part):]
            used = width(line)
        lines.append(line.rstrip())
    return lines


class Tui:
    def __init__(self, screen):
        self.screen = screen
        self.loop = GLib.MainLoop()
        self.client = Client(self.queue_reload, self.on_presence)
        source = Gio.SettingsSchemaSource.get_default()
        schema = source and source.lookup("org.gnome.desktop.interface", True)
        self.settings = Gio.Settings.new("org.gnome.desktop.interface") if schema and schema.has_key("accent-color") \
            else None
        self.data = {"state": "disconnected", "phone": None, "messages": []}
        self.version = 0  # counts snapshots, for lines_cache
        self.lines_cache = (None, [])
        self.conversations = []
        self.current = None  # key of the selected or open conversation
        self.draft_address = None  # a new number without a conversation yet
        self.focus = "list"  # or "compose" (a conversation) or "number" (a new one)
        self.text, self.cursor = "", 0
        self.number = ""
        self.matches, self.match = [], 0
        self.dismissed = None
        self.scroll = 0  # lines up from the newest
        self.notice = ""
        self.reload_queued = False
        self.focused = True  # the terminal reports changes (focus_reporting); it was just started, so assume so
        self.viewing = None  # what the service was last told is in view
        self.hung_up = False
        try:
            self.drafts = dict(json.loads(STATE.read_text())["drafts"])  # conversation key → unsent text
        except (OSError, ValueError, KeyError, TypeError):
            self.drafts = {}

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
            self.version += 1
            self.conversations = group(data["messages"], data.get("pinned", ()))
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
        open_ = self.focused and self.focus == "compose"
        c = self.conversation() if open_ else None
        key = c.key if c else self.current if open_ and self.current else ""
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

    def box(self, y, x, h, w, attr):
        """A rounded frame; the active pane's is in the accent colour, the others are dim."""
        self.put(y, x, "╭" + "─" * (w - 2) + "╮", w, attr)
        for row in range(y + 1, y + h - 1):
            self.put(row, x, "│", 1, attr)
            self.put(row, x + w - 1, "│", 1, attr)
        self.put(y + h - 1, x, "╰" + "─" * (w - 2) + "╯", w, attr)

    def label(self, y, x, room, parts):
        """Text set into a frame's border: [(text, attr), ...], padded with a space each side."""
        for text, attr in parts:
            if room < 4:
                return
            text = fit(f" {text} ", room)
            self.put(y, x, text, room, attr)
            x, room = x + width(text), room - width(text)

    def draw(self):
        screen = self.screen
        screen.erase()
        rows, cols = screen.getmaxyx()
        if rows < 9 or cols < 30:
            self.put(0, 0, "Messages: make the terminal bigger", cols)
            screen.refresh()
            return
        frame = self.colors["accent"] | curses.A_BOLD
        cursor = None
        if self.focus == "list":
            self.box(0, 0, rows - 1, cols, frame)
            unread = sum(bool(c.unread()) for c in self.conversations)
            self.label(0, 2, cols - 4, [("Messages", frame)] + ([(f"{unread} unread", self.colors["unread"])]
                                                                 if unread else []))
            self.draw_list(cols, rows - 2)
        else:
            self.box(0, 0, rows - 4, cols, curses.A_DIM)
            self.box(rows - 4, 0, 3, cols, frame)
            self.draw_titles(cols, rows)
            self.draw_thread(2, cols - 4, rows - 6, rows - 5)
            cursor = self.draw_input(2, cols - 4, rows - 3)
        self.draw_footer(cols, rows - 1)
        curses.curs_set(1 if cursor else 0)
        if cursor:
            screen.move(*cursor)
        screen.refresh()

    def draw_titles(self, cols, rows):
        on = self.colors["accent"] | curses.A_BOLD
        parts = [("‹ Messages", curses.A_DIM)]
        c = self.conversation()
        address = c.address if c else self.draft_address
        if self.focus == "number":
            parts.append(("New message", on))
        elif address:
            title = c.title if c else format_number(address)
            parts.append((title, on))
            if title != format_number(address):
                parts.append((format_number(address), curses.A_DIM))
        self.label(0, 2, cols - 4, parts)
        self.label(rows - 4, 2, cols - 4, [("To" if self.focus == "number" else "Message", on)])

    def draw_list(self, cols, height):
        """Each conversation is a name line and a preview line, with a rule under it."""
        if not self.conversations:
            self.put(2, 3, "No messages yet (n writes one)", cols - 5, curses.A_DIM)
            return
        index = next((i for i, c in enumerate(self.conversations) if c.key == self.current), 0)
        per = 3
        first = max(0, index - height // per + 1)
        room = cols - 6  # text between the bar column and the frame, with a space each side
        y = 1
        for i, c in enumerate(self.conversations[first:], start=first):
            if y + 1 > height:
                break
            selected = c.key == self.current
            unread = len(c.unread())
            fill = self.colors["selected"] if selected else 0
            if selected:
                for row in (y, y + 1):
                    self.put(row, 1, " " * (cols - 2), cols - 2, fill)
            elif unread:
                for row in (y, y + 1):
                    self.put(row, 1, "▌", 1, self.colors["unread"])
            when = short_time(c.last["time"])
            if c.pinned:
                when = "📌 " + when
            self.put(y, 3, c.title, room - width(when) - 2, fill | curses.A_BOLD)
            self.put(y, 3 + room - width(when), when, width(when), fill or curses.A_DIM)
            badge = f"{unread} new" if unread else ""
            if badge:
                self.put(y + 1, 3 + room - width(badge), badge, width(badge),
                         fill | curses.A_BOLD if selected else self.colors["unread"] | curses.A_BOLD)
            preview_room = room - (width(badge) + 2 if badge else 0)
            draft = self.drafts.get(c.key)
            if draft:
                self.put(y + 1, 3, "Draft: ", preview_room, fill | curses.A_BOLD if selected else self.colors["warn"])
                self.put(y + 1, 10, loose(draft), preview_room - 7, fill or curses.A_DIM)
            else:
                last = c.last
                prefix = "" if last["incoming"] else ("Not sent: " if last.get("status") == "failed" else "You: ")
                self.put(y + 1, 3, prefix + loose(body(last)), preview_room,
                         fill or (0 if unread else curses.A_DIM))
            if y + 2 <= height and i + 1 < len(self.conversations):
                self.put(y + 2, 3, "─" * room, room, curses.A_DIM)
            y += per

    def thread_lines(self, room):
        """(indent, text, attr) for every line of the shown conversation, oldest first. Wrapping a long
        conversation is slow, so the lines are kept until the messages, the width or the connection change."""
        key = (self.version, self.current, room, self.connected())
        if self.lines_cache[0] != key:
            self.lines_cache = (key, self.layout_thread(room))
        return self.lines_cache[1]

    def layout_thread(self, room):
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
                    meta += "  (^R retry, ^X delete)"
                elif m.get("status") == "queued":
                    meta += "  (^X delete)"
                lines.append((1 if m["incoming"] else room - width(meta) - 2, meta,
                              curses.A_DIM | (self.colors["warn"] if m.get("status") == "failed" else 0)))
        return lines

    def draw_thread(self, x, room, height, bottom):
        lines = [] if self.focus == "number" else self.thread_lines(room)
        if not lines:
            message = {"number": "Type the phone number below"}.get(
                self.focus, "Write the first message below" if self.draft_address else "No conversation selected")
            self.put(2, x + (room - width(message)) // 2, message, room, curses.A_DIM)
            return
        self.scroll = max(0, min(self.scroll, len(lines) - height))
        end = len(lines) - self.scroll
        for y, (indent, text, attr) in enumerate(lines[max(0, end - height):end], start=1):
            if indent is not None:
                self.put(y, x + max(indent, 0), text, room - max(indent, 0), attr)
        if self.scroll:
            more = f"↓ {self.scroll} more"
            self.label(bottom, x + room - width(more) - 2, width(more) + 2, [(more, self.colors["accent"])])

    def draw_input(self, x, room, y):
        """The text field; returns where the cursor goes."""
        if self.focus == "number":
            label, text, cursor = "", self.number, len(self.number)
        else:
            label, text, cursor = "› ", self.text, self.cursor
        placeholder = not text
        if placeholder:
            text = {"number": "Phone number",
                    "compose": "Text message  (:code: for emoji)"}.get(self.focus, "Enter to write")
            if not (self.conversation() or self.draft_address or self.focus == "number"):
                text = ""
        self.put(y, x, label, room, self.colors["accent"] | curses.A_BOLD)
        avail = room - width(label) - 1
        start = 0
        if not placeholder:  # keep the cursor in view on long texts
            while width(text[start:cursor]) > avail:
                start += 1
        self.put(y, x + width(label), fit(text[start:], avail), avail, curses.A_DIM if placeholder else 0)
        if self.matches and self.focus == "compose":
            self.draw_matches(x, room, y - 3)
        return y, x + width(label) + (0 if placeholder else width(text[start:cursor]))

    def draw_footer(self, cols, y):
        state = self.data["state"]
        phone = self.data.get("phone") or "phone"
        status = {"connected": phone, "connecting": f"connecting to {phone}…", "unpaired": "no phone paired",
                  "gone": "service not running (s starts it)"}.get(state, f"{phone} not connected")
        good = state == "connected"
        self.put(y, 1, "●", 1, self.colors["ok" if good else "warn"])
        self.put(y, 3, status, cols - 4, curses.A_DIM if good else self.colors["warn"])
        x = 3 + width(status) + 3
        if self.notice:
            self.put(y, x, self.notice, cols - x - 1, self.colors["accent"])
            return
        hints = {"list": [("↑↓", "choose"), ("→", "open"), ("n", "new"), ("p", "pin"), ("r", "retry"),
                          ("x", "delete"), ("q", "quit")],
                 "compose": [("⏎", "send"), ("↑↓", "scroll"), ("←", "back"), (":", "emoji"), ("^U", "clear")],
                 "number": [("⏎", "open"), ("Esc", "cancel")]}[self.focus]
        for key, what in hints:  # whole hints only, never a cut-off one
            if x + width(key) + 1 + width(what) > cols - 1:
                break
            self.put(y, x, key, width(key), curses.A_BOLD)
            self.put(y, x + width(key) + 1, what, width(what), curses.A_DIM)
            x += width(key) + width(what) + 3

    def draw_matches(self, x, room, bottom):
        box = min(room, 40)
        for i, (code, emoji) in enumerate(reversed(self.matches)):
            index = len(self.matches) - 1 - i
            attr = self.colors["selected"] if index == self.match else curses.A_REVERSE
            line = f" {emoji}  :{code}:"
            self.put(bottom - i, x, line + " " * (box - width(line)), box, attr)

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
            rows = self.screen.getmaxyx()[0]
            up = key == curses.KEY_PPAGE
            if self.focus == "list":
                self.select(max(1, (rows - 2) // 3) * (-1 if up else 1))
            else:
                self.scroll = max(0, self.scroll + max(1, rows - 7) * (1 if up else -1))
            return
        {"list": self.list_key, "compose": self.compose_key, "number": self.number_key}[self.focus](key)

    def select(self, step):
        if not self.conversations:
            return
        index = next((i for i, c in enumerate(self.conversations) if c.key == self.current), -1)
        index = max(0, min(len(self.conversations) - 1, index + step))
        self.current, self.draft_address = self.conversations[index].key, None

    def open(self):
        """Show the selected conversation, with its draft in the text field."""
        if not (self.conversation() or self.draft_address):
            return
        self.focus, self.scroll = "compose", 0
        self.text = self.drafts.pop(self.current, "")
        self.cursor = len(self.text)
        self.matches = []
        self.save_drafts()
        self.mark_read()

    def back(self):
        """Back to the list; text not sent yet stays as the conversation's draft."""
        if self.focus == "compose" and self.text.strip():
            if self.conversation():
                self.drafts[self.current] = self.text
                self.save_drafts()
            else:  # a new number with nothing sent has no place in the list to keep it
                self.notice = "Draft not kept: this conversation has no messages yet"
        if self.focus != "list" and not self.conversation() and self.conversations:
            self.current, self.draft_address = self.conversations[0].key, None
        self.focus, self.text, self.cursor, self.matches = "list", "", 0, []
        self.mark_read()

    def save_drafts(self):
        write_private(STATE, {"drafts": self.drafts})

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
            self.open()
        elif key in ("n", "\x0e"):
            self.focus, self.number, self.scroll = "number", "", 0
        elif key == "p" and self.conversation():
            c = self.conversation()
            _result, error = self.client.call("Pin", "(sb)", c.key, not c.pinned)
            self.notice = error or ("Unpinned" if c.pinned else "Pinned to the top")
        elif key == "r":
            self.retry()
        elif key == "x":
            self.delete_unsent()
        elif key == "s" and self.data["state"] == "gone":
            self.notice = "Starting the service…" if self.client.start() else "The service won't start"
        elif key in ("q", "\x11"):
            self.loop.quit()

    def retry(self):
        failed = self.unsent(("failed",))
        for m in failed:  # oldest first, so they still go out in order
            self.client.call("Retry", "(s)", m["id"])
        self.notice = f"Retrying {len(failed)}" if failed else "Nothing to retry"

    def delete_unsent(self):
        unsent = self.unsent(("failed", "queued"))
        if unsent:
            self.client.call("Delete", "(s)", unsent[-1]["id"])
            self.notice = "Deleted the last unsent message"
        else:
            self.notice = "Nothing unsent to delete"

    def number_key(self, key):
        if key in ("\n", "\r", curses.KEY_ENTER):
            number = clean_number(self.number)
            if number:
                key_ = conversation_key(number)
                existing = next((c for c in self.conversations if c.key == key_), None)
                self.current = key_
                self.draft_address = None if existing else number
                self.open()
        elif key == "\x1b" or key == curses.KEY_LEFT and not self.number:
            self.back()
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
                self.back()
            return
        if key == curses.KEY_LEFT and self.cursor == 0:
            self.back()
            return
        if key in (curses.KEY_UP, curses.KEY_DOWN):
            self.scroll = max(0, self.scroll + (1 if key == curses.KEY_UP else -1))
            return
        if key == "\x12":
            self.retry()
        elif key == "\x18":
            self.delete_unsent()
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
        self.follow_accent()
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
        signal_add(GLib.PRIORITY_DEFAULT, signal.SIGHUP, self.on_hangup)
        self.reload()
        self.loop.run()
        self.back()  # keep what was being written
        if self.hung_up:  # the terminal is gone, so there is nothing to restore
            os._exit(0)

    def on_hangup(self):
        self.hung_up = True
        self.loop.quit()
        return GLib.SOURCE_REMOVE

    def make_colors(self):
        """The system accent with white text on it, like the window; incoming bubbles inverted, so they read on
        light and dark themes. Terminals that can't redefine colours get their own blue and bright white."""
        if not curses.has_colors():
            return {"accent": curses.A_BOLD, "warn": curses.A_BOLD, "unread": curses.A_BOLD, "ok": curses.A_BOLD, "out": curses.A_REVERSE,
                    "failed": curses.A_REVERSE, "selected": curses.A_REVERSE, "in": curses.A_REVERSE}
        self.own_palette = curses.can_change_color() and curses.COLORS > WHITE_SLOT
        if self.own_palette:
            accent, white = ACCENT_SLOT, WHITE_SLOT
            curses.init_color(white, 1000, 1000, 1000)
            self.set_accent()
        else:
            accent, white = curses.COLOR_BLUE, 15 if curses.COLORS >= 16 else curses.COLOR_WHITE
        pairs = {"accent": (accent, -1), "warn": (curses.COLOR_RED, -1), "ok": (curses.COLOR_GREEN, -1),
                 "unread": (curses.COLOR_RED, -1),
                 "out": (white, accent), "failed": (white, curses.COLOR_RED), "selected": (white, accent)}
        colors = {}
        for n, (name, (fg, bg)) in enumerate(pairs.items(), start=1):
            curses.init_pair(n, fg, bg)
            colors[name] = curses.color_pair(n)
        colors["in"] = curses.A_REVERSE
        return colors

    def set_accent(self):
        name = self.settings.get_string("accent-color") if self.settings else "blue"
        rgb = ACCENTS.get(name, ACCENTS["blue"])
        curses.init_color(ACCENT_SLOT, *(int(rgb[i:i + 2], 16) * 1000 // 255 for i in (1, 3, 5)))

    def follow_accent(self):
        """Redraw in the new accent when it changes in Settings."""
        if self.settings and getattr(self, "own_palette", False):
            self.settings.connect("changed::accent-color", lambda *_: (self.set_accent(), self.draw()))


@contextlib.contextmanager
def focus_reporting():
    """Have the terminal send ESC [ I / ESC [ O when it gains or loses focus."""
    sys.__stdout__.write("\x1b[?1004h")
    sys.__stdout__.flush()
    try:
        yield
    finally:  # also give the terminal back the palette entries the accent and white took over
        sys.__stdout__.write(f"\x1b[?1004l\x1b]104;{ACCENT_SLOT};{WHITE_SLOT}\x1b\\")
        sys.__stdout__.flush()


def main(screen):
    with focus_reporting():
        Tui(screen).run()


if __name__ == "__main__":
    locale.setlocale(locale.LC_ALL, "")
    curses.wrapper(main)
