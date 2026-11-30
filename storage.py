"""Bot state in Postgres (Neon): invites, usage limits, cooldowns, flight cache, update IDs.

Serverless instances share nothing in memory, so everything that must survive between
messages lives here. Limits and cooldowns are single atomic SQL statements, so they
still hold when two requests arrive at the same moment.

One connection is opened per Telegram update (see `session()`); calls made outside a
session (e.g. local polling) open a short connection of their own.
"""

import contextvars
import json
import random
from contextlib import asynccontextmanager
from datetime import datetime
from zoneinfo import ZoneInfo

import psycopg
from psycopg.types.json import Jsonb

_current_conn: contextvars.ContextVar = contextvars.ContextVar("db_conn", default=None)


class Storage:
    def __init__(self, dsn: str, home_tz: str, daily_limit: int, monthly_limit: int):
        self.dsn = dsn
        self.tz = ZoneInfo(home_tz)
        self.daily_limit = daily_limit
        self.monthly_limit = monthly_limit

    # ---------- connections ----------
    async def _connect(self) -> psycopg.AsyncConnection:
        # prepare_threshold=None: required behind Neon's connection pooler (PgBouncer)
        return await psycopg.AsyncConnection.connect(
            self.dsn, autocommit=True, prepare_threshold=None, connect_timeout=10)

    @asynccontextmanager
    async def session(self):
        """Share one connection for everything done while handling one update."""
        conn = await self._connect()
        token = _current_conn.set(conn)
        try:
            yield conn
        finally:
            _current_conn.reset(token)
            await conn.close()

    @asynccontextmanager
    async def _conn(self):
        conn = _current_conn.get()
        if conn is not None:
            yield conn
        else:
            async with self.session() as c:
                yield c

    async def _one(self, sql: str, params: tuple = ()):
        async with self._conn() as conn:
            cur = await conn.execute(sql, params)
            return await cur.fetchone() if cur.description else None

    # ---------- invites ----------
    async def is_authorized(self, chat_id: int) -> bool:
        return await self._one("SELECT 1 FROM authorized_chats WHERE chat_id = %s", (chat_id,)) is not None

    async def authorize(self, chat_id: int) -> None:
        await self._one("INSERT INTO authorized_chats (chat_id) VALUES (%s) ON CONFLICT DO NOTHING",
                        (chat_id,))

    # ---------- limits ----------
    async def _take(self, period: str, limit: int) -> bool:
        """Add 1 to the counter unless it already reached `limit`. True if allowed."""
        row = await self._one(
            """INSERT INTO usage_counters (period, count) VALUES (%s, 1)
               ON CONFLICT (period) DO UPDATE SET count = usage_counters.count + 1
               WHERE usage_counters.count < %s
               RETURNING count""",
            (period, limit))
        return row is not None and row[0] <= limit

    def _day(self) -> str:
        return "day:" + datetime.now(self.tz).strftime("%Y-%m-%d")

    def _month(self) -> str:
        return "month:" + datetime.now(self.tz).strftime("%Y-%m")

    async def try_use_lookup(self) -> bool:
        """One user action (search or refresh). False when today's limit is used up."""
        return await self._take(self._day(), self.daily_limit)

    async def try_use_aeroapi_call(self) -> bool:
        """One paid AeroAPI request. False when this month's limit is used up."""
        return await self._take(self._month(), self.monthly_limit)

    async def usage_summary(self) -> str:
        async def count(period: str) -> int:
            row = await self._one("SELECT count FROM usage_counters WHERE period = %s", (period,))
            return row[0] if row else 0
        return (f"Lookups today: {await count(self._day())}/{self.daily_limit}\n"
                f"AeroAPI calls this month: {await count(self._month())}/{self.monthly_limit}")

    # ---------- cooldowns ----------
    async def claim_cooldown(self, key: str, seconds: int) -> int:
        """Start a cooldown if none is running. Returns 0 if allowed now, else seconds left."""
        row = await self._one(
            """INSERT INTO cooldowns (key, until) VALUES (%s, now() + make_interval(secs => %s))
               ON CONFLICT (key) DO UPDATE SET until = EXCLUDED.until
               WHERE cooldowns.until <= now()
               RETURNING until""",
            (key, seconds))
        if row is not None:
            return 0
        left = await self._one(
            "SELECT GREATEST(0, CEIL(EXTRACT(EPOCH FROM until - now())))::int FROM cooldowns WHERE key = %s",
            (key,))
        return max(1, left[0]) if left else 0

    async def release_cooldown(self, key: str) -> None:
        """Undo a cooldown when the action failed, so the user can retry right away."""
        await self._one("DELETE FROM cooldowns WHERE key = %s", (key,))

    # ---------- flight cache ----------
    async def remember(self, flight: dict) -> None:
        await self._one(
            """INSERT INTO flight_cache (fa_flight_id, data, saved_at) VALUES (%s, %s, now())
               ON CONFLICT (fa_flight_id) DO UPDATE SET data = EXCLUDED.data, saved_at = now()""",
            (flight["fa_flight_id"], Jsonb(flight)))

    async def cached(self, fa_flight_id: str, max_age_sec: int | None) -> dict | None:
        if max_age_sec is None:
            row = await self._one("SELECT data FROM flight_cache WHERE fa_flight_id = %s",
                                  (fa_flight_id,))
        else:
            row = await self._one(
                """SELECT data FROM flight_cache
                   WHERE fa_flight_id = %s AND saved_at > now() - make_interval(secs => %s)""",
                (fa_flight_id, max_age_sec))
        if not row:
            return None
        return row[0] if isinstance(row[0], dict) else json.loads(row[0])

    # ---------- duplicate updates ----------
    async def first_time(self, update_id: int) -> bool:
        """True the first time an update ID is seen. Telegram re-sends on slow replies."""
        row = await self._one(
            "INSERT INTO processed_updates (update_id) VALUES (%s) ON CONFLICT DO NOTHING RETURNING 1",
            (update_id,))
        if random.random() < 0.05:  # occasional housekeeping keeps the free 1 GB far away
            await self.cleanup()
        return row is not None

    async def cleanup(self) -> None:
        async with self._conn() as conn:
            await conn.execute("DELETE FROM processed_updates WHERE received_at < now() - interval '3 days'")
            await conn.execute("DELETE FROM flight_cache WHERE saved_at < now() - interval '3 days'")
            await conn.execute("DELETE FROM cooldowns WHERE until < now() - interval '1 day'")
            await conn.execute("DELETE FROM usage_counters WHERE period LIKE 'day:%' "
                               "AND period < 'day:' || to_char(now() - interval '60 days', 'YYYY-MM-DD')")
