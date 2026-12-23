"""Quick answers for launcher.py: maths, time zones, currency, weather and stocks.

Each lookup takes the lowercase query and returns None when the query isn't meant for it. Otherwise it returns
either an Answer straight away (maths, and times for cities in the tz database) or a Pending, whose fetch()
does the network request and is run off the UI thread. All services are free and need no account or key:
  weather   Open-Meteo forecast and geocoding (CC BY 4.0)    weather [place]   (no place: the last one used)
  time      Python's tz database, else Open-Meteo geocoding  time in <place>, time <place>, <place> time
  currency  Frankfurter (European Central Bank daily rates)  100 usd to cad, 5 eur in inr, usd to cad
  stocks    Yahoo Finance's public quote data (delayed)      stock aapl, stock apple, $shop.to, $btc-usd
"""
import ast
import json
import math
import operator
import os
import re
import urllib.error
import urllib.parse
import urllib.request
import zoneinfo
from datetime import datetime
from pathlib import Path

CACHE = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "dev.jasper.launcher"
TIMEOUT = 6
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) dev.jasper.launcher"  # Yahoo rejects requests without one


class Answer:
    def __init__(self, title, sub, icon, copy=None, source=""):
        self.title, self.sub, self.icon, self.source = title, sub, icon, source  # source: tooltip credit
        self.copy = copy if copy is not None else title


class Pending:
    """A lookup that needs the network: shown as `title` until fetch() returns an Answer (or raises)."""

    def __init__(self, key, title, icon, fetch):
        self.key, self.title, self.icon, self.fetch = key, title, icon, fetch


class LookupFailed(Exception):
    """A failed lookup; the message is shown to the user."""


def get_json(url, **params):
    if params:
        url += "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            return json.load(response)
    except urllib.error.HTTPError as err:
        if err.code == 404:
            return None
        raise LookupFailed(f"{urllib.parse.urlsplit(url).hostname} answered {err.code}") from err
    except (OSError, ValueError) as err:
        raise LookupFailed(f"Couldn't reach {urllib.parse.urlsplit(url).hostname}") from err


def number(value, digits=2):
    """1234.5 -> '1,234.50'; tiny or huge values keep their significant digits."""
    if value != 0 and abs(value) < 0.01:
        return f"{value:.4g}"
    return f"{value:,.{digits}f}"


# ---------- maths ----------

OPERATORS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
             ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.USub: operator.neg, ast.UAdd: operator.pos}
FUNCTIONS = {"sqrt": math.sqrt, "sin": math.sin, "cos": math.cos, "tan": math.tan, "log": math.log10,
             "ln": math.log, "abs": abs, "round": round, "floor": math.floor, "ceil": math.ceil}
CONSTANTS = {"pi": math.pi, "e": math.e}


def calculate(text):
    """Evaluate a maths expression (numbers, + - * / // % ^ **, parentheses, FUNCTIONS and CONSTANTS) safely,
    returning the result as a string, or None if text isn't one. A bare number or constant doesn't count."""
    text = text.replace("^", "**").replace("×", "*").replace("÷", "/").replace(",", "")
    if not any(ch.isdigit() for ch in text) and not any(c in text for c in CONSTANTS):
        return None

    def ev(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return node.value
        if isinstance(node, ast.Name) and node.id in CONSTANTS:
            return CONSTANTS[node.id]
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Pow):  # floats, so huge powers overflow
            return math.pow(ev(node.left), ev(node.right))
        if isinstance(node, ast.BinOp) and type(node.op) in OPERATORS:
            return OPERATORS[type(node.op)](ev(node.left), ev(node.right))
        if isinstance(node, ast.UnaryOp) and type(node.op) in OPERATORS:
            return OPERATORS[type(node.op)](ev(node.operand))
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in FUNCTIONS
                and len(node.args) == 1 and not node.keywords):
            return FUNCTIONS[node.func.id](ev(node.args[0]))
        raise ValueError("not a maths expression")

    try:
        tree = ast.parse(text.strip(), mode="eval").body
        if isinstance(tree, (ast.Constant, ast.Name)):
            return None
        value = ev(tree)
    except (SyntaxError, ValueError, ArithmeticError, TypeError):
        return None
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        if value.is_integer() and abs(value) < 1e15:
            return str(int(value))
        return f"{value:.12g}"
    return str(value)


def maths(query):
    result = calculate(query)
    if result is None:
        return None
    return Answer(f"= {result}", "Enter to copy the result", "accessories-calculator-symbolic", result)


# ---------- places (Open-Meteo geocoding) ----------

def find_place(name):
    data = get_json("https://geocoding-api.open-meteo.com/v1/search", name=name, count=1)
    results = (data or {}).get("results")
    if not results:
        raise LookupFailed(f"No place called “{name}”")
    return results[0]


def place_label(place):
    parts = [place["name"]]
    for key in ("admin1", "country"):
        if place.get(key) and place[key] not in parts:
            parts.append(place[key])
    return ", ".join(parts[:2])


# ---------- time zones ----------

TIME_PATTERNS = [re.compile(p) for p in (r"^time (?:in |at )?(.+)$", r"^(.+?) time$", r"^what time is it in (.+)$")]
ZONE_ALIASES = {"utc": "UTC", "gmt": "Etc/GMT", "zulu": "UTC"}


def zones_by_city():
    zones = {}
    for zone in zoneinfo.available_timezones():
        if "/" in zone and not zone.startswith(("Etc/", "SystemV/", "posix/", "right/")):
            zones.setdefault(zone.rsplit("/", 1)[1].replace("_", " ").lower(), zone)
    return zones


_zones = None


def time_answer(zone_name, label):
    zone = zoneinfo.ZoneInfo(zone_name)
    there = datetime.now(zone)
    here = datetime.now().astimezone()
    diff = (there.utcoffset() - here.utcoffset()).total_seconds() / 3600
    if diff == 0:
        relative = "same time as here"
    else:
        hours = f"{abs(diff):g} hour{'s' if abs(diff) != 1 else ''}"
        relative = f"{hours} {'ahead' if diff > 0 else 'behind'}"
    offset = there.strftime("%z")
    sign = "-" if offset[0] == "-" else "+"
    utc = f"UTC{sign}{int(offset[1:3])}" + (f":{offset[3:]}" if offset[3:] != "00" else "")
    clock = there.strftime("%-I:%M %p")
    return Answer(f"{clock} in {label}", f"{there.strftime('%A %-d %B')} · {zone_name} · {utc} · {relative}",
                  "preferences-system-time-symbolic", clock)


def timezone(query):
    global _zones
    place = next((m.group(1).strip() for p in TIME_PATTERNS if (m := p.match(query))), None)
    if not place:
        return None
    if place in ZONE_ALIASES:
        return time_answer(ZONE_ALIASES[place], place.upper())
    _zones = _zones or zones_by_city()
    if place in _zones:
        return time_answer(_zones[place], place.title())

    def fetch():
        found = find_place(place)
        return time_answer(found["timezone"], place_label(found))

    return Pending(f"time:{place}", f"Looking up the time in {place.title()}…", "preferences-system-time-symbolic",
                   fetch)


# ---------- currency ----------

CURRENCY = re.compile(r"^(?:(\d[\d,]*(?:\.\d+)?)\s*)?([a-z]{3})\s+(?:to|in|into|as)\s+([a-z]{3})$")


def currency(query):
    m = CURRENCY.match(query)
    if not m:
        return None
    amount = float((m.group(1) or "1").replace(",", ""))
    source, target = m.group(2).upper(), m.group(3).upper()

    def fetch():
        data = get_json("https://api.frankfurter.dev/v1/latest", amount=amount, **{"from": source, "to": target})
        if not data or target not in data.get("rates", {}):
            raise LookupFailed(f"No exchange rate for {source} to {target}")
        result = data["rates"][target]
        rate = result / amount if amount else 0
        digits = 4 if amount == 1 else 2  # "usd to cad" asks for the rate itself
        return Answer(f"{number(amount, 0 if amount.is_integer() else 2)} {source} = {number(result, digits)} {target}",
                      f"1 {source} = {number(rate, 4)} {target} · rate of {data['date']}",
                      "accessories-calculator-symbolic", f"{result:.{digits}f}",
                      "European Central Bank reference rates via Frankfurter")

    return Pending(f"fx:{amount}:{source}:{target}", f"Converting {source} to {target}…",
                   "accessories-calculator-symbolic", fetch)


# ---------- weather ----------

WEATHER = re.compile(r"^(?:weather|forecast)(?:\s+(?:in\s+)?(.+))?$")
WMO = {  # code: (description, icon)
    0: ("Clear", "weather-clear"), 1: ("Mostly clear", "weather-clear"), 2: ("Partly cloudy", "weather-few-clouds"),
    3: ("Overcast", "weather-overcast"), 45: ("Fog", "weather-fog"), 48: ("Freezing fog", "weather-fog"),
    51: ("Light drizzle", "weather-showers-scattered"), 53: ("Drizzle", "weather-showers-scattered"),
    55: ("Heavy drizzle", "weather-showers"), 56: ("Freezing drizzle", "weather-showers"),
    57: ("Freezing drizzle", "weather-showers"), 61: ("Light rain", "weather-showers-scattered"),
    63: ("Rain", "weather-showers"), 65: ("Heavy rain", "weather-showers"), 66: ("Freezing rain", "weather-showers"),
    67: ("Freezing rain", "weather-showers"), 71: ("Light snow", "weather-snow"), 73: ("Snow", "weather-snow"),
    75: ("Heavy snow", "weather-snow"), 77: ("Snow grains", "weather-snow"),
    80: ("Rain showers", "weather-showers-scattered"), 81: ("Rain showers", "weather-showers"),
    82: ("Violent rain showers", "weather-showers"), 85: ("Snow showers", "weather-snow"),
    86: ("Heavy snow showers", "weather-snow"), 95: ("Thunderstorm", "weather-storm"),
    96: ("Thunderstorm with hail", "weather-storm"), 99: ("Thunderstorm with hail", "weather-storm"),
}
LAST_PLACE = CACHE / "weather-place.json"


def weather(query):
    m = WEATHER.match(query)
    if not m:
        return None
    name = (m.group(1) or "").strip()
    if not name:
        try:
            saved = json.loads(LAST_PLACE.read_text())
        except (OSError, ValueError):
            return Answer("Weather: add a place", "For example “weather Toronto”; it's remembered for next time",
                          "weather-few-clouds-symbolic", "")
    else:
        saved = None

    def fetch():
        place = saved or find_place(name)
        if saved is None:
            CACHE.mkdir(parents=True, exist_ok=True)
            LAST_PLACE.write_text(json.dumps({k: place.get(k) for k in
                                              ("name", "admin1", "country", "latitude", "longitude")}))
        data = get_json("https://api.open-meteo.com/v1/forecast", latitude=place["latitude"],
                        longitude=place["longitude"], timezone="auto", forecast_days=1,
                        current="temperature_2m,apparent_temperature,weather_code,wind_speed_10m,is_day",
                        daily="temperature_2m_max,temperature_2m_min,precipitation_probability_max")
        now, day = data["current"], data["daily"]
        text, icon = WMO.get(now["weather_code"], ("Unknown", "weather-overcast"))
        if not now.get("is_day", 1) and icon in ("weather-clear", "weather-few-clouds"):
            icon += "-night"
        temp = f"{round(now['temperature_2m'])}°C"
        details = [f"Feels like {round(now['apparent_temperature'])}°",
                   f"High {round(day['temperature_2m_max'][0])}° low {round(day['temperature_2m_min'][0])}°",
                   f"Wind {round(now['wind_speed_10m'])} km/h"]
        if day.get("precipitation_probability_max", [None])[0]:
            details.insert(2, f"{day['precipitation_probability_max'][0]}% rain/snow")
        return Answer(f"{temp} · {text} in {place_label(place)}", " · ".join(details), f"{icon}-symbolic",
                      f"{temp}, {text.lower()}", "Weather data by Open-Meteo.com (CC BY 4.0)")

    label = name.title() if name else saved["name"]
    return Pending(f"weather:{name or saved['name']}", f"Getting the weather for {label}…",
                   "weather-few-clouds-symbolic", fetch)


# ---------- stocks ----------

STOCK = re.compile(r"^(?:stocks?\s+|\$)([a-z0-9.^=\-]+(?:\s+[a-z0-9.&\-]+)*)$")


def quote(symbol):
    data = get_json(f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol)}",
                    range="1d", interval="1d")
    result = ((data or {}).get("chart") or {}).get("result")
    return result[0]["meta"] if result else None


def stock(query):
    m = STOCK.match(query)
    if not m:
        return None
    wanted = m.group(1).strip()

    def fetch():
        meta = quote(wanted.upper()) if " " not in wanted else None
        if meta is None:  # not a ticker: search by company name
            found = get_json("https://query1.finance.yahoo.com/v1/finance/search", q=wanted, quotesCount=5,
                             newsCount=0)
            symbols = [q["symbol"] for q in (found or {}).get("quotes", [])
                       if q.get("quoteType") in ("EQUITY", "ETF", "INDEX", "MUTUALFUND", "CRYPTOCURRENCY")]
            meta = quote(symbols[0]) if symbols else None
        if meta is None:
            raise LookupFailed(f"No stock found for “{wanted}”")
        price, previous = meta["regularMarketPrice"], meta.get("chartPreviousClose") or meta.get("previousClose")
        change = f" {'▲' if price >= previous else '▼'} {abs(price / previous - 1) * 100:.2f}%" if previous else ""
        when = datetime.fromtimestamp(meta["regularMarketTime"]).strftime("%a %-I:%M %p")
        name = meta.get("longName") or meta.get("shortName") or meta["symbol"]
        exchange = meta.get("fullExchangeName") or meta.get("exchangeName", "")
        icon = "go-up-symbolic" if not previous or price >= previous else "go-down-symbolic"
        return Answer(f"{meta['symbol']}  {number(price)} {meta.get('currency', '')}{change}",
                      f"{name} · {exchange} · {when}", icon, f"{price}", "Yahoo Finance, delayed by about 15 minutes")

    return Pending(f"stock:{wanted}", f"Looking up {wanted.upper()}…", "go-up-symbolic", fetch)


LOOKUPS = [maths, currency, timezone, weather, stock]


def lookup(query):
    """The first lookup that wants this query: an Answer, a Pending, or None."""
    for find in LOOKUPS:
        found = find(query)
        if found is not None:
            return found
    return None
