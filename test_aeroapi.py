"""
AeroAPI + adsb.fi test for the flight tracker bot.

Usage:
    # Easiest: put AEROAPI_KEY in a .env file in the same folder, then run
    python3 test_aeroapi.py TR160 CGK

    # Or set it in the terminal instead:
    # macOS / Linux
    export AEROAPI_KEY="your-key"
    python3 test_aeroapi.py TR160 CGK

    # Windows (PowerShell)
    $env:AEROAPI_KEY="your-key"
    python test_aeroapi.py TR160 CGK

Args:
    1) flight number (TR160 or TGW160)
    2) destination IATA code for the "search by city" test (default: CGK)

The output never prints your key, so it is safe to paste back into chat.
Expected cost: about 2-3 AeroAPI calls (well under $0.10).
"""

import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo
except ImportError:  # Python < 3.9
    ZoneInfo = None

BASE = "https://aeroapi.flightaware.com/aeroapi"
SGT = "Asia/Singapore"


def get_json(url, headers=None):
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")[:300]
        return e.code, {"error": body}
    except Exception as e:  # network, timeout, bad JSON
        return None, {"error": str(e)}


def aero(path, key):
    return get_json(BASE + path, {"x-apikey": key, "Accept": "application/json"})


def to_icao(flight):
    f = flight.upper().replace(" ", "")
    return "TGW" + f[2:] if f.startswith("TR") else f


def local(iso, tz_name):
    if not iso:
        return "—"
    dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    if ZoneInfo and tz_name:
        try:
            dt = dt.astimezone(ZoneInfo(tz_name))
        except Exception:
            return dt.strftime("%m-%d %H:%M") + " UTC(!)"
    return dt.strftime("%m-%d %H:%M")


def pick_today(flights):
    """Pick the flight closest to now (the one the bot would show)."""
    now = datetime.now(timezone.utc)

    def dist(f):
        t = f.get("scheduled_out") or f.get("scheduled_off")
        if not t:
            return timedelta(days=999)
        return abs(datetime.fromisoformat(t.replace("Z", "+00:00")) - now)

    return min(flights, key=dist) if flights else None


def test_flight(ident, key):
    print(f"\n=== 1. Flight lookup: {ident} ===")
    status, data = aero(f"/flights/{ident}?ident_type=designator", key)
    print(f"HTTP {status}")
    flights = data.get("flights", [])
    print(f"Flights returned: {len(flights)}")
    if not flights:
        print(data)
        return None

    f = pick_today(flights)
    o, d = f.get("origin") or {}, f.get("destination") or {}
    otz, dtz = o.get("timezone"), d.get("timezone")

    print(f"Status        : {f.get('status')}")
    print(f"Route         : {o.get('code_iata')} -> {d.get('code_iata')}")
    print(f"Timezones     : {otz} / {dtz}")
    print(f"Aircraft      : {f.get('aircraft_type')}  reg {f.get('registration')}")
    print(f"Terminal      : origin {f.get('terminal_origin')} / dest {f.get('terminal_destination')}")
    print(f"Cancelled/Div : {f.get('cancelled')} / {f.get('diverted')}")
    print(f"Delay (sec)   : dep {f.get('departure_delay')} / arr {f.get('arrival_delay')}")
    print("Times (local)   scheduled      estimated      actual")
    for ev, tz in (("out", otz), ("off", otz), ("on", dtz), ("in", dtz)):
        print(f"  {ev:<4}          {local(f.get('scheduled_' + ev), tz):<14} "
              f"{local(f.get('estimated_' + ev), tz):<14} {local(f.get('actual_' + ev), tz)}")

    filled = [k for k in ("actual_out", "actual_off", "actual_on", "actual_in") if f.get(k)]
    print(f"Actual times filled: {filled or 'none yet'}")
    return f


def test_search(dest, key):
    print(f"\n=== 2. Search: TR departures from Changi to {dest} (next 24h) ===")
    now = datetime.now(timezone.utc).replace(microsecond=0)
    start = now.isoformat().replace("+00:00", "Z")
    end = (now + timedelta(hours=24)).isoformat().replace("+00:00", "Z")
    path = (f"/airports/WSSS/flights/scheduled_departures"
            f"?airline=TGW&start={start}&end={end}&max_pages=1")
    status, data = aero(path, key)
    print(f"HTTP {status}")
    deps = data.get("scheduled_departures", [])
    print(f"TR departures in page: {len(deps)} (more pages: {bool(data.get('links'))})")
    hits = [x for x in deps if (x.get("destination") or {}).get("code_iata") == dest.upper()]
    print(f"Matches to {dest.upper()}: {len(hits)}")
    for x in hits:
        print(f"  {x.get('ident_iata')}  dep {local(x.get('scheduled_out'), SGT)} SGT  "
              f"terminal {x.get('terminal_origin')}")
    if not deps:
        print(data)


def test_position(ident, aero_flight):
    print(f"\n=== 3. Position: adsb.fi {ident} ===")
    status, data = get_json(f"https://opendata.adsb.fi/api/v2/callsign/{ident}")
    print(f"HTTP {status}")
    ac = (data.get("ac") or [])
    if not ac:
        print("Not airborne / no signal right now (normal if the flight is on the ground).")
        return
    a = ac[0]
    print(f"Lat/Lon : {a.get('lat')}, {a.get('lon')}")
    print(f"Alt/GS  : {a.get('alt_baro')} ft / {a.get('gs')} kt")
    print(f"Seen    : {a.get('seen_pos')} s ago")
    print(f"Reg/Type: {a.get('r')} / {a.get('t')}")
    if aero_flight:
        same = (a.get("r") or "").upper() == (aero_flight.get("registration") or "").upper()
        print(f"Registration matches AeroAPI: {same}")


def test_usage(key):
    print("\n=== 4. Account usage (may lag a few minutes) ===")
    status, data = aero("/account/usage", key)
    print(f"HTTP {status}")
    print(json.dumps(data, indent=2)[:800])


def load_env_file():
    """Read KEY=VALUE lines from a .env file next to this script (no extra install)."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def main():
    load_env_file()
    key = os.environ.get("AEROAPI_KEY")
    if not key or key.startswith("paste-"):
        sys.exit("Set AEROAPI_KEY in .env (or as an environment variable) first.")
    flight = sys.argv[1] if len(sys.argv) > 1 else "TR160"
    dest = sys.argv[2] if len(sys.argv) > 2 else "CGK"
    ident = to_icao(flight)

    f = test_flight(ident, key)
    test_search(dest, key)
    test_position(ident, f)
    test_usage(key)
    print("\nDone. Paste everything above back into the chat.")


if __name__ == "__main__":
    main()
