-- Flight tracker bot: tables in Neon Postgres.
-- Safe to run more than once (python bot_admin.py init-db).

-- Chats that opened the invite link
CREATE TABLE IF NOT EXISTS authorized_chats (
    chat_id    BIGINT PRIMARY KEY,
    added_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Usage counters: 'day:2026-11-30' (searches + refreshes), 'month:2026-11' (AeroAPI calls)
CREATE TABLE IF NOT EXISTS usage_counters (
    period     TEXT PRIMARY KEY,
    count      INTEGER NOT NULL
);

-- 5-minute limits on Refresh / Live location, per chat and flight
CREATE TABLE IF NOT EXISTS cooldowns (
    key        TEXT PRIMARY KEY,
    until      TIMESTAMPTZ NOT NULL
);

-- Flights recently shown, so tapping a button doesn't need another paid lookup
CREATE TABLE IF NOT EXISTS flight_cache (
    fa_flight_id TEXT PRIMARY KEY,
    data         JSONB NOT NULL,
    saved_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Telegram update IDs already handled, so a re-sent update is not processed twice
CREATE TABLE IF NOT EXISTS processed_updates (
    update_id    BIGINT PRIMARY KEY,
    received_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
