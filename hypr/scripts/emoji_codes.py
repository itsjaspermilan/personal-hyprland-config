"""Slack-style :shortcodes: for emoji, for Messages (messages.py and messages_tui.py).

Every emoji in GTK's emoji data gets a code made from its name (:party_popper:, :face_with_tears_of_joy:), and
the common Slack/GitHub names (:tada:, :joy:, :+1:) are aliases on top. complete() also matches GTK's keywords,
so :lol finds 😂. Only the GTK library is loaded, not a display, so the terminal app can use it too.
"""
import re

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk  # noqa: E402,F401  (importing Gtk registers its emoji data)

SKIN_TONE_MARK = 0x1F3FB  # GTK's placeholder for "has skin tones"
# A code starts the text or follows a space, punctuation or another emoji, so "12:30:45" stays as typed
CODE = re.compile(r"(?<!\w):([a-z0-9_+\-]+):")
TYPING = re.compile(r"(?<!\w):([a-z0-9_+\-]{2,})$")  # a code being typed, just before the cursor
FINISHED = re.compile(r"(?<!\w):([a-z0-9_+\-]+):$")  # one just closed with its second colon

ALIASES = {
    "smile": "😄", "smiley": "😃", "grin": "😁", "grinning": "😀", "laughing": "😆", "sweat_smile": "😅",
    "joy": "😂", "rofl": "🤣", "slightly_smiling_face": "🙂", "upside_down_face": "🙃", "wink": "😉",
    "blush": "😊", "innocent": "😇", "heart_eyes": "😍", "star_struck": "🤩", "kissing_heart": "😘",
    "yum": "😋", "stuck_out_tongue": "😛", "stuck_out_tongue_winking_eye": "😜", "zany_face": "🤪",
    "money_mouth_face": "🤑", "hugging_face": "🤗", "hugs": "🤗", "thinking_face": "🤔", "thinking": "🤔",
    "zipper_mouth_face": "🤐", "neutral_face": "😐", "expressionless": "😑", "no_mouth": "😶",
    "smirk": "😏", "unamused": "😒", "roll_eyes": "🙄", "rolling_eyes": "🙄", "grimacing": "😬",
    "relieved": "😌", "pensive": "😔", "sleepy": "😪", "sleeping": "😴", "mask": "😷", "nerd_face": "🤓",
    "sunglasses": "😎", "cowboy_hat_face": "🤠", "partying_face": "🥳", "confused": "😕", "worried": "😟",
    "open_mouth": "😮", "astonished": "😲", "flushed": "😳", "pleading_face": "🥺", "cry": "😢", "sob": "😭",
    "scream": "😱", "confounded": "😖", "disappointed": "😞", "sweat": "😓", "weary": "😩",
    "tired_face": "😫", "yawning_face": "🥱", "triumph": "😤", "rage": "😡", "angry": "😠",
    "skull": "💀", "poop": "💩", "hankey": "💩", "clown_face": "🤡", "ghost": "👻", "alien": "👽",
    "robot": "🤖", "see_no_evil": "🙈", "hear_no_evil": "🙉", "speak_no_evil": "🙊", "facepalm": "🤦",
    "shrug": "🤷", "wave": "👋", "ok_hand": "👌", "pinched_fingers": "🤌", "v": "✌️", "crossed_fingers": "🤞",
    "point_left": "👈", "point_right": "👉", "point_up": "☝️", "point_down": "👇", "+1": "👍",
    "thumbsup": "👍", "-1": "👎", "thumbsdown": "👎", "fist": "✊", "punch": "👊", "clap": "👏",
    "raised_hands": "🙌", "open_hands": "👐", "pray": "🙏", "handshake": "🤝", "muscle": "💪", "eyes": "👀",
    "heart": "❤️", "orange_heart": "🧡", "yellow_heart": "💛", "green_heart": "💚", "blue_heart": "💙",
    "purple_heart": "💜", "black_heart": "🖤", "white_heart": "🤍", "brown_heart": "🤎", "broken_heart": "💔",
    "two_hearts": "💕", "sparkling_heart": "💖", "heartpulse": "💗", "revolving_hearts": "💞",
    "kiss": "💋", "100": "💯", "fire": "🔥", "sparkles": "✨", "star": "⭐", "star2": "🌟", "boom": "💥",
    "zzz": "💤", "tada": "🎉", "confetti_ball": "🎊", "balloon": "🎈", "gift": "🎁", "birthday": "🎂",
    "cake": "🍰", "trophy": "🏆", "medal": "🏅", "white_check_mark": "✅", "heavy_check_mark": "✔️",
    "x": "❌", "warning": "⚠️", "no_entry": "⛔", "question": "❓", "exclamation": "❗", "bulb": "💡",
    "moneybag": "💰", "rocket": "🚀", "airplane": "✈️", "car": "🚗", "house": "🏠", "sunny": "☀️",
    "rainbow": "🌈", "snowflake": "❄️", "umbrella": "☔", "zap": "⚡", "christmas_tree": "🎄", "santa": "🎅",
    "jack_o_lantern": "🎃", "dog": "🐶", "cat": "🐱", "unicorn": "🦄", "coffee": "☕", "tea": "🍵",
    "beer": "🍺", "beers": "🍻", "wine_glass": "🍷", "champagne": "🍾", "pizza": "🍕", "hamburger": "🍔",
    "fries": "🍟", "taco": "🌮", "popcorn": "🍿", "doughnut": "🍩", "cookie": "🍪", "apple": "🍎",
    "musical_note": "🎵", "notes": "🎶", "camera": "📷", "phone": "📱", "computer": "💻", "tv": "📺",
    "calendar": "📅", "lock": "🔒", "key": "🔑", "hourglass": "⌛", "alarm_clock": "⏰", "mag": "🔍",
    "link": "🔗", "pushpin": "📌", "memo": "📝", "books": "📚", "email": "📧", "soccer": "⚽",
    "basketball": "🏀", "running": "🏃", "dancer": "💃", "baby": "👶", "pray_tone": "🙏", "ok": "🆗",
    "cool": "🆒", "new": "🆕", "sos": "🆘", "flag_ca": "🇨🇦", "flag_in": "🇮🇳", "flag_us": "🇺🇸",
}


def _code(name):
    return re.sub(r"[^a-z0-9+\-]+", "_", name.lower()).strip("_")


def _load():
    """(codes: code -> emoji, entries: [(code, emoji, keywords)]) from GTK's English emoji data."""
    codes, entries = dict(ALIASES), [(code, emoji, ()) for code, emoji in ALIASES.items()]
    try:
        data = Gio.resources_lookup_data("/org/gtk/libgtk/emoji/en.data", Gio.ResourceLookupFlags.NONE)
        items = GLib.Variant.new_from_bytes(GLib.VariantType("a(aussasu)"), data, True).unpack()
    except GLib.Error:
        items = []
    for codepoints, name, _short, keywords, _group in items:
        emoji = "".join(chr(c) for c in codepoints if c != SKIN_TONE_MARK)
        code = _code(name)
        if code and code not in codes:
            codes[code] = emoji
            entries.append((code, emoji, tuple(keywords)))
    return codes, entries


CODES, ENTRIES = _load()


def replace_codes(text):
    """Turn every known :code: in text into its emoji; unknown ones stay as typed."""
    return CODE.sub(lambda m: CODES.get(m.group(1), m.group(0)), text)


def typing(text_before_cursor):
    """The partial code (without the colon) being typed at the cursor, or None."""
    match = TYPING.search(text_before_cursor)
    return match.group(1) if match else None


def finished(text_before_cursor):
    """(where it starts, emoji) if the text ends in a complete known :code:, else None."""
    match = FINISHED.search(text_before_cursor)
    return (match.start(), CODES[match.group(1)]) if match and match.group(1) in CODES else None


def complete(query, limit=8):
    """[(code, emoji)] for a partial code: aliases and names starting with it first, then words and keywords."""
    query = query.lower()
    ranked, seen = [], set()
    for code, emoji, keywords in ENTRIES:
        if code.startswith(query):
            rank = 0 if code in ALIASES else 1
        elif any(word.startswith(query) for word in code.split("_")):
            rank = 2
        elif any(keyword.startswith(query) for keyword in keywords):
            rank = 3
        else:
            continue
        ranked.append((rank, len(code), code, emoji))
    out = []
    for _rank, _length, code, emoji in sorted(ranked):
        if emoji not in seen:
            seen.add(emoji)
            out.append((code, emoji))
            if len(out) == limit:
                break
    return out
