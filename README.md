# Scoot flight tracker bot

Personal Telegram bot that shows a Scoot (TR) flight's status, its return flight,
and live position. Kept fully separate from the logbook bot: its own repo, bot token,
API key and database.

**Deploying:** see [DEPLOY.md](DEPLOY.md) (Vercel + Neon, free, with security checklist).

## Architecture
- **Vercel** (FastAPI, `app.py`): Telegram sends each update to `/api/telegram` (webhook).
  Requests without the secret header are rejected.
- **Neon Postgres**: invites, daily/monthly usage limits, flight cache,
  processed update IDs. Limits are enforced with atomic SQL, so they hold across instances.
- **FlightAware AeroAPI**: flight status (Personal tier, ~$5 free per month).
- **Live position** (📍 button, shown on a Telegram map), tried in order:
  1. adsb.fi + adsb.lol (free, no key), asked at the same time
  2. FlightAware's last known position (1 AeroAPI call, counts as a lookup)
  3. otherwise a link to the flight on Flightradar24

## Using it
- `160`, `TR160`, `SQ8534` — flight by number (closest flights to now)
- `Kunming`, `KMG`, `today i fly to Kunming` — flights to that city
- `China` — pick a city from buttons (no lookup cost until you tap)
- add `tomorrow` / `tmr` for tomorrow
- Picking an outbound flight also shows its return (even number out, next odd back)
- `/usage` — today's lookups and this month's AeroAPI calls

## Files
| File | Purpose |
|---|---|
| `app.py` | Vercel entry point: webhook, secret check, duplicate guard |
| `bot.py` | Telegram handlers; `python bot.py` runs them locally with polling |
| `storage.py` | Postgres storage (limits, cache, invites) |
| `schema.sql` | Database tables |
| `bot_admin.py` | Setup: secrets, init-db, set/delete webhook, usage |
| `flight_api.py` | AeroAPI and ADS-B requests |
| `card.py` | Status card, buttons, position message |
| `parsing.py` | Reads flight numbers, cities, countries and "tomorrow" |
| `config.py` | Settings from environment variables / `.env` |
| `vercel.json` | Singapore region, 30 s limit, files left out of the deploy |
| `test_aeroapi.py` | Stand-alone AeroAPI test |
