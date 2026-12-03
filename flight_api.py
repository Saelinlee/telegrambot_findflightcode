"""Data sources: FlightAware AeroAPI for flight status; adsb.fi + adsb.lol (free) for live
position, with AeroAPI's last known position as a paid fallback."""

import asyncio
import logging
from datetime import datetime, timezone

import httpx

from storage import Storage

log = logging.getLogger(__name__)

AEROAPI_BASE = "https://aeroapi.flightaware.com/aeroapi"
POSITION_SOURCES = (
    ("adsb.fi", "https://opendata.adsb.fi/api/v2/callsign/{cs}"),  # includes registration + type
    ("adsb.lol", "https://api.adsb.lol/v2/callsign/{cs}"),         # same format, other receivers
)


class LimitReached(Exception):
    """The monthly AeroAPI call limit in .env has been reached."""


class DataUnavailable(Exception):
    """The data source failed or refused the request."""


class AeroApi:
    def __init__(self, key: str, airline_icao: str, storage: Storage, client: httpx.AsyncClient):
        self.key = key
        self.airline = airline_icao
        self.storage = storage
        self.client = client

    async def _get(self, path: str, params: dict) -> dict:
        if not await self.storage.try_use_aeroapi_call():
            raise LimitReached
        try:
            r = await self.client.get(
                AEROAPI_BASE + path, params=params,
                headers={"x-apikey": self.key, "Accept": "application/json"}, timeout=20,
            )
        except httpx.HTTPError as e:
            log.warning("AeroAPI network error on %s: %s", path, e)
            raise DataUnavailable from e
        if r.status_code != 200:
            log.warning("AeroAPI HTTP %s on %s: %s", r.status_code, path, r.text[:200])
            raise DataUnavailable
        return r.json()

    async def flights_by_number(self, ident: str) -> list[dict]:
        data = await self._get(f"/flights/{ident}", {"ident_type": "designator"})
        return data.get("flights", [])

    async def flight_by_id(self, fa_flight_id: str) -> dict | None:
        data = await self._get(f"/flights/{fa_flight_id}", {"ident_type": "fa_flight_id"})
        flights = data.get("flights", [])
        return flights[0] if flights else None

    async def flight_position(self, fa_flight_id: str) -> dict:
        """FlightAware's track summary: last_position plus actual_off / actual_on.
        Covers areas the free networks miss (FlightAware also uses satellite ADS-B)."""
        return await self._get(f"/flights/{fa_flight_id}/position", {})

    async def arrivals_to(self, airport: str, start_iso: str, end_iso: str) -> list[dict]:
        """This airline's flights scheduled to arrive at `airport` in the window (not yet arrived)."""
        data = await self._get(
            f"/airports/{airport}/flights/scheduled_arrivals",
            # AeroAPI rejects "airline" and "type" together; airline alone is enough.
            {"airline": self.airline, "start": start_iso, "end": end_iso, "max_pages": 1},
        )
        return data.get("scheduled_arrivals", [])


def aeroapi_position(last: dict | None, now: datetime | None = None) -> dict | None:
    """AeroAPI last_position in the same shape as an ADS-B aircraft record."""
    if not last or last.get("latitude") is None or last.get("longitude") is None:
        return None
    seen = 0.0
    try:
        ts = datetime.fromisoformat(last["timestamp"].replace("Z", "+00:00"))
        seen = max(0.0, ((now or datetime.now(timezone.utc)) - ts).total_seconds())
    except (KeyError, ValueError, TypeError, AttributeError):
        pass
    alt = last.get("altitude")  # hundreds of feet
    return {"lat": last["latitude"], "lon": last["longitude"],
            "alt_baro": alt * 100 if alt is not None else None,
            "gs": last.get("groundspeed"), "seen_pos": seen, "source": "FlightAware"}


async def _one_source(client: httpx.AsyncClient, name: str, url: str) -> dict | None:
    try:
        r = await client.get(url, timeout=10, headers={"User-Agent": "personal-flight-bot"})
    except httpx.HTTPError as e:
        log.warning("Position %s failed: %s", name, e)
        return None
    if r.status_code != 200:
        log.warning("Position %s HTTP %s", name, r.status_code)
        return None
    try:
        aircraft = [a for a in (r.json().get("ac") or [])
                    if a.get("lat") is not None and a.get("lon") is not None]
    except ValueError:
        log.warning("Position %s: not JSON", name)
        return None
    log.info("Position %s: %d aircraft", name, len(aircraft))
    if not aircraft:
        return None
    best = min(aircraft, key=lambda a: a.get("seen_pos") or a.get("seen") or 0)
    return {**best, "source": name}


async def live_position(client: httpx.AsyncClient, callsign: str) -> dict | None:
    """Freshest position from the free ADS-B networks (asked at the same time).
    None = no network sees it right now, or none answered."""
    found = await asyncio.gather(*(_one_source(client, name, url.format(cs=callsign))
                                   for name, url in POSITION_SOURCES))
    found = [a for a in found if a]
    if not found:
        return None
    return min(found, key=lambda a: a.get("seen_pos") or a.get("seen") or 0)
