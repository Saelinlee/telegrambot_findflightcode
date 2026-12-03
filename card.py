"""Build the messages the bot sends: status card, buttons, position text."""

from datetime import datetime, timezone
from html import escape
from urllib.parse import quote
from zoneinfo import ZoneInfo

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

DELAY_THRESHOLD_MIN = 5


# ---------- time helpers ----------
def parse_iso(iso: str | None) -> datetime | None:
    if not iso:
        return None
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except (ValueError, TypeError, AttributeError):
        return None


# ICAO airport-code prefix -> ISO 3166 two-letter country code. Longest prefix wins,
# so e.g. "WBS" (Brunei) beats "WB" (Malaysian Borneo) and "ZK" (North Korea) beats "Z".
_ICAO_COUNTRY = {
    "WS": "SG", "WI": "ID", "WA": "ID", "WM": "MY", "WB": "MY", "WBS": "BN",
    "VT": "TH", "RP": "PH", "VV": "VN", "VD": "KH", "VL": "LA", "VY": "MM",
    "VH": "HK", "VM": "MO", "RC": "TW", "Z": "CN", "ZK": "KP", "ZM": "MN",
    "RK": "KR", "RJ": "JP", "RO": "JP",
    "VO": "IN", "VI": "IN", "VA": "IN", "VE": "IN", "VG": "BD", "VR": "MV",
    "VC": "LK", "VN": "NP", "Y": "AU", "NZ": "NZ",
    "OE": "SA", "OM": "AE", "OT": "QA", "LG": "GR", "ED": "DE", "LT": "TR",
    "EG": "GB", "PH": "US", "K": "US",
}
HOME_COUNTRY = "SG"


def country_of(airport: dict) -> str:
    """Two-letter country code from the airport's ICAO code, or "" if unknown."""
    icao = (airport.get("code_icao") or airport.get("code") or "").upper()
    if len(icao) != 4:
        return ""
    for n in (3, 2, 1):
        if icao[:n] in _ICAO_COUNTRY:
            return _ICAO_COUNTRY[icao[:n]]
    return ""


def place_name(airport: dict) -> str:
    """City for the card title, with the country code outside Singapore: "Coimbatore, IN"."""
    city = escape(airport.get("city") or airport.get("code_iata") or "?")
    country = country_of(airport)
    return f"{city}, {country}" if country and country != HOME_COUNTRY else city


def tz_of(airport: dict, fallback: str) -> ZoneInfo:
    try:
        return ZoneInfo(airport.get("timezone") or fallback)
    except Exception:
        return ZoneInfo(fallback)


def hhmm(dt: datetime | None, tz: ZoneInfo) -> str:
    return dt.astimezone(tz).strftime("%H:%M") if dt else "—"


def duration_text(seconds: float) -> str:
    minutes = int(round(seconds / 60))
    h, m = divmod(minutes, 60)
    return f"{h}h {m:02d}m" if h else f"{m}m"


def offset_text(minutes: int) -> str:
    h, m = divmod(abs(minutes), 60)
    parts = ([f"{h} hr"] if h else []) + ([f"{m} min"] if m else [])
    return " ".join(parts)


def _first(f: dict, *keys: str) -> datetime | None:
    for k in keys:
        dt = parse_iso(f.get(k))
        if dt:
            return dt
    return None


# ---------- status ----------
def status_line(f: dict, dest_tz: ZoneInfo) -> str:
    if f.get("cancelled"):
        return "Cancelled"
    if f.get("diverted"):
        return "Diverted"
    landed = _first(f, "actual_on", "actual_in")
    if landed:
        return f"Landed {hhmm(landed, dest_tz)}"
    if f.get("actual_off"):
        late = round((f.get("arrival_delay") or 0) / 60)
        return f"In flight · {late} min late" if late >= DELAY_THRESHOLD_MIN else "In flight"
    late = round((f.get("departure_delay") or 0) / 60)
    if late >= DELAY_THRESHOLD_MIN:
        return f"Delayed {late} min"
    return "On time"


def day_text(dt: datetime, tz: ZoneInfo) -> str:
    """e.g. "Wed 3 Dec" in the airport's local time."""
    local = dt.astimezone(tz)
    return f"{local:%a} {local.day} {local:%b}"


def _time_field(f: dict, kind: str, tz: ZoneInfo) -> tuple[str, str, str, str]:
    """kind = 'out' (departure) or 'in' (arrival).
    Returns (label, local time, local date, scheduled time if it differs, else "")."""
    alt = "off" if kind == "out" else "on"
    sched = _first(f, f"scheduled_{kind}", f"scheduled_{alt}")
    actual = _first(f, f"actual_{kind}", f"actual_{alt}")
    estimate = _first(f, f"estimated_{kind}", f"estimated_{alt}")
    shown = actual or estimate or sched
    if kind == "out":
        label = "Departed" if actual else "Departs"
    else:
        label = "Arrived" if actual else "Arrives"
    date = day_text(shown, tz) if shown else ""
    late = hhmm(sched, tz) if sched and shown and abs((shown - sched).total_seconds()) >= 60 else ""
    return label, hhmm(shown, tz), date, late


def _tz_note(f: dict, home_tz: ZoneInfo, home_name: str) -> str:
    """One short line, e.g. "🕐 Local times · Jakarta is 1 hr behind Singapore"."""
    parts = []
    for end, kind in (("origin", "out"), ("destination", "in")):
        ap = f.get(end) or {}
        tz = tz_of(ap, str(home_tz))
        when = _first(f, f"scheduled_{kind}", f"estimated_{kind}") or datetime.now(timezone.utc)
        diff = int((when.astimezone(tz).utcoffset() - when.astimezone(home_tz).utcoffset())
                   .total_seconds() // 60)
        if diff:
            city = escape(ap.get("city") or ap.get("code_iata") or "There")
            rel = "ahead of" if diff > 0 else "behind"
            parts.append(f"{city} is {offset_text(diff)} {rel} {home_name}")
    return "🕐 Local times · " + (" · ".join(parts) if parts else f"same as {home_name}")


def flight_card(f: dict, home_tz_name: str, now: datetime | None = None) -> str:
    home_tz = ZoneInfo(home_tz_name)
    o, d = f.get("origin") or {}, f.get("destination") or {}
    otz, dtz = tz_of(o, home_tz_name), tz_of(d, home_tz_name)
    ident = escape(f.get("ident_iata") or f.get("ident") or "?")
    o_city, d_city = place_name(o), place_name(d)
    # Flights back to Singapore get ↩️; the header is otherwise identical, and it survives Refresh.
    icon = "↩️" if d.get("code_iata") == "SIN" else "✈️"

    def where(ap: dict, terminal: str | None) -> str:
        code = escape(ap.get("code_iata") or ap.get("code") or "")
        return f"{code} T{escape(str(terminal))}" if terminal else code

    dep = _time_field(f, "out", otz)
    arr = _time_field(f, "in", dtz)
    date_w = max(len(dep[2]), len(arr[2]))

    def time_rows(field: tuple[str, str, str, str], ap: dict, terminal: str | None) -> list:
        label, time, date, sched = field
        rows = [(label, f"{time}  {date:<{date_w}}  {where(ap, terminal)}".rstrip())]
        if sched:
            rows.append(("", f"(sched. {sched})"))
        return rows

    sched_out = _first(f, "scheduled_out", "scheduled_off")
    sched_in = _first(f, "scheduled_in", "scheduled_on")
    if sched_out and sched_in:
        duration = duration_text((sched_in - sched_out).total_seconds())
    elif f.get("filed_ete"):
        duration = duration_text(f["filed_ete"])
    else:
        duration = "—"

    rows = [
        *time_rows(dep, o, f.get("terminal_origin")),
        *time_rows(arr, d, f.get("terminal_destination")),
        ("Duration", duration),
        ("Status", status_line(f, dtz)),
    ]
    body = "\n".join(f"{label:<9} {value}" for label, value in rows)

    now = now or datetime.now(timezone.utc)
    parts = [
        f"{icon} <b>{ident}</b>  {o_city} → {d_city}",
        f"<pre>{body}</pre>",
        _tz_note(f, home_tz, "Singapore"),
        f"<i>Updated {day_text(now, home_tz)} {hhmm(now, home_tz)} SGT</i>",
    ]
    return "\n".join(p for p in parts if p)


def tracker_url(f: dict) -> str:
    """Flightradar24 page for the flight, addressed by its ICAO callsign (e.g. TGW740)."""
    callsign = f.get("ident_icao") or f.get("ident") or f["fa_flight_id"].split("-")[0]
    return f"https://www.flightradar24.com/{quote(callsign.strip().upper(), safe='')}"


def tracker_button(f: dict) -> InlineKeyboardMarkup:
    """Last resort when no source has a position: open the flight on Flightradar24."""
    return InlineKeyboardMarkup([[InlineKeyboardButton("🌐 Open in Flightradar24", url=tracker_url(f))]])


def card_buttons(f: dict) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("📍 Live location", callback_data=f"p:{f['fa_flight_id']}"),
        InlineKeyboardButton("🔄 Refresh", callback_data=f"r:{f['fa_flight_id']}"),
    ]])


def city_buttons(city_keys: list[str], days_ahead: int, period: str | None = None,
                 per_row: int = 3) -> InlineKeyboardMarkup:
    """City picker for a country. No paid lookup happens until a city is tapped."""
    buttons = [InlineKeyboardButton(k.upper() if len(k) == 3 else k.title(),
                                    callback_data=f"c:{days_ahead}:{period or '-'}:{k}")
               for k in city_keys]
    return InlineKeyboardMarkup([buttons[i:i + per_row] for i in range(0, len(buttons), per_row)])


def short_status(f: dict, home_tz_name: str) -> str:
    """Status for a button label: Scheduled instead of On time for flights not yet departed."""
    text = status_line(f, tz_of(f.get("destination") or {}, home_tz_name))
    return "Scheduled" if text == "On time" else text


def candidate_buttons(flights: list[dict], home_tz_name: str, limit: int = 8,
                      same_flight: bool = False) -> InlineKeyboardMarkup:
    """One button per flight, with the local departure date so repeats are distinguishable.
    same_flight=True drops the flight number (all the same) and adds the status instead."""
    rows = []
    for f in flights[:limit]:
        o = f.get("origin") or {}
        d = f.get("destination") or {}
        dep = _first(f, "scheduled_out", "scheduled_off")
        when = dep.astimezone(tz_of(o, home_tz_name)).strftime("%a %d %b %H:%M") if dep else "—"
        route = f"{o.get('code_iata', '?')}→{d.get('code_iata', '?')}"
        if same_flight:
            text = f"{when} {route} · {short_status(f, home_tz_name)}"
        else:
            text = f"{f.get('ident_iata') or f.get('ident')} · {when} {route}"
        rows.append([InlineKeyboardButton(text, callback_data=f"s:{f['fa_flight_id']}")])
    return InlineKeyboardMarkup(rows)



def position_text(f: dict, ac: dict, registration_mismatch: bool) -> str:
    ident = escape(f.get("ident_iata") or f.get("ident") or "")
    alt = ac.get("alt_baro")
    alt_text = "on ground" if alt == "ground" else (f"{int(alt):,} ft" if alt is not None else "alt —")
    gs = ac.get("gs")
    speed = f"{int(gs)} kt" if gs is not None else "speed —"
    seen = ac.get("seen_pos") or ac.get("seen") or 0
    seen_text = "just now" if seen < 60 else f"{int(seen // 60)} min ago"
    source = f" · {escape(ac['source'])}" if ac.get("source") else ""
    lines = [f"📍 <b>{ident}</b> · {alt_text} · {speed}", f"Last signal {seen_text}{source}"]
    if registration_mismatch:
        lines.append("⚠️ Aircraft registration differs from the flight record — "
                     "this may be a different aircraft.")
    return "\n".join(lines)
