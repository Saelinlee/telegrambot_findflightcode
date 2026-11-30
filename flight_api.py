"""Data sources: AeroAPI for flight status, adsb.fi (backup adsb.lol) for live position."""

import logging

import httpx

from storage import Storage

log = logging.getLogger(__name__)

AEROAPI_BASE = "https://aeroapi.flightaware.com/aeroapi"
POSITION_SOURCES = (
    "https://opendata.adsb.fi/api/v2/callsign/{cs}",  # includes registration + type
    "https://api.adsb.lol/v2/callsign/{cs}",          # backup, same format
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

    async def arrivals_to(self, airport: str, start_iso: str, end_iso: str) -> list[dict]:
        """This airline's flights scheduled to arrive at `airport` in the window (not yet arrived)."""
        data = await self._get(
            f"/airports/{airport}/flights/scheduled_arrivals",
            # AeroAPI rejects "airline" and "type" together; airline alone is enough.
            {"airline": self.airline, "start": start_iso, "end": end_iso, "max_pages": 1},
        )
        return data.get("scheduled_arrivals", [])


async def live_position(client: httpx.AsyncClient, callsign: str) -> dict | None:
    """Current position from community ADS-B networks. None = no signal right now."""
    any_answered = False
    for url in POSITION_SOURCES:
        try:
            r = await client.get(url.format(cs=callsign), timeout=15,
                                 headers={"User-Agent": "personal-flight-bot"})
            if r.status_code != 200:
                continue
            any_answered = True
            for ac in r.json().get("ac") or []:
                if ac.get("lat") is not None and ac.get("lon") is not None:
                    return ac
            # Not visible on this network; the other one may have different receivers.
        except (httpx.HTTPError, ValueError) as e:
            log.warning("Position source failed (%s): %s", url, e)
    if any_answered:
        return None
    raise DataUnavailable
