"""Scoot flight tracker — Telegram handlers.

On Vercel, app.py feeds Telegram updates (webhook) into these handlers.
For local testing, `python bot.py` runs the same handlers with polling
(delete the webhook first: python bot_admin.py delete-webhook).

Invite link (share only with people who should use it):
      https://t.me/<your_bot_username>?start=<INVITE_CODE>
"""

import asyncio
import hmac
import logging
import sys
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
from telegram import Update
from telegram.constants import ParseMode
from telegram.error import BadRequest
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler,
                          ContextTypes, MessageHandler, filters)

import card
import config
from flight_api import AeroApi, DataUnavailable, LimitReached, aeroapi_position, live_position
from parsing import CITY_BY_KEY, destination_query, parse
from storage import Storage

log = logging.getLogger("flightbot")

HOME_TZ = ZoneInfo(config.HOME_TIMEZONE)

# Departure-time windows in local time at the departure airport, as (from, to) hours of the
# chosen day; 27 means 3am the next day. Gaps (10-12, 20-21) are intentional; if no flight
# falls inside a window, the bot says so and shows every flight instead.
PERIOD_HOURS = {"morning": (3, 10), "day": (12, 20), "night": (21, 27)}
PERIOD_NAME = {"morning": "morning", "day": "afternoon/evening", "night": "night"}
CACHE_TTL_SEC = 10 * 60
MAX_CANDIDATES = 8

WELCOME = (  # sent once, after the invite link
    "Hi ToonEe, send me a flight number or where you're flying:\n"
    "• <code>160</code> or <code>TR160</code>\n"
    "• <code>Kunming</code> or <code>KMG</code>\n"
    "Even a country name works!\n\n"
    "So where are you flying today?"
)
HELP = (  # /help and messages the bot can't read
    "Send or forward a message with a flight number or where you're flying:\n"
    "• <code>160</code> or <code>TR160</code>\n"
    "• <code>Kunming</code> or <code>KMG</code>\n"
    "• <code>today i fly to Kunming</code>\n"
    "• <code>China</code> → pick the city\n"
    "• add <code>tomorrow</code> for tomorrow\n"
    "• add <code>morning</code>, <code>afternoon</code> or <code>tonight</code> to narrow it down\n\n"
    "Pick a flight to see its status and the return flight to Singapore.\n"
    "🔄 Refresh counts as a lookup. 📍 Live location shows the plane on a map: free sources "
    "first, then FlightAware (counts as a lookup), else a Flightradar24 link.\n"
    "/usage shows today's lookups.\n\n"
    "All times are local to each airport."
)
MSG_DAILY = "Daily lookup limit reached. It resets at midnight (Singapore time)."
MSG_MONTHLY = "Monthly lookup limit reached. It resets on the 1st."
MSG_DOWN = "Flight data is temporarily unavailable. Please try again in a few minutes."


class FlightBot:
    def __init__(self, storage: Storage) -> None:
        self.storage = storage
        self.client: httpx.AsyncClient | None = None
        self.api: AeroApi | None = None

    # ---------- lifecycle ----------
    async def start_clients(self, app: Application) -> None:
        self.client = httpx.AsyncClient()
        self.api = AeroApi(config.AEROAPI_KEY, config.AIRLINE_ICAO, self.storage, self.client)

    async def stop_clients(self, app: Application) -> None:
        if self.client:
            await self.client.aclose()

    # ---------- helpers ----------
    async def _allowed(self, update: Update) -> bool:
        chat = update.effective_chat
        return bool(chat and await self.storage.is_authorized(chat.id))

    async def _remember(self, f: dict) -> None:
        await self.storage.remember(f)

    async def _cached(self, fid: str, max_age: int | None = CACHE_TTL_SEC) -> dict | None:
        return await self.storage.cached(fid, max_age)

    def _target_date(self, days_ahead: int):
        return (datetime.now(HOME_TZ) + timedelta(days=days_ahead)).date()

    @staticmethod
    def _local_departure_date(f: dict):
        dep = card.parse_iso(f.get("scheduled_out") or f.get("scheduled_off"))
        if not dep:
            return None
        return dep.astimezone(card.tz_of(f.get("origin") or {}, config.HOME_TIMEZONE)).date()

    @staticmethod
    def _in_period(f: dict, period: str, day) -> bool:
        """Does the flight leave inside the period window of `day`, in departure-airport time?"""
        dep = card.parse_iso(f.get("scheduled_out") or f.get("scheduled_off"))
        if not dep:
            return False
        tz = card.tz_of(f.get("origin") or {}, config.HOME_TIMEZONE)
        midnight = datetime.combine(day, datetime.min.time(), tz)
        start_h, end_h = PERIOD_HOURS[period]
        return midnight + timedelta(hours=start_h) <= dep < midnight + timedelta(hours=end_h)

    def _apply_period(self, flights: list[dict], q, day, what: str, day_text: str):
        """Keep flights in the asked time window. Returns (flights, note); the note explains
        a fallback to all flights when none match."""
        if not q.period:
            return flights, ""
        matched = [f for f in flights if self._in_period(f, q.period, day)]
        if matched:
            return matched, ""
        return flights, f"No {PERIOD_NAME[q.period]} {what} {day_text}, so here are all of them."

    async def _send_card(self, message, f: dict, title: str = "") -> None:
        await self._remember(f)
        await message.reply_text(title + card.flight_card(f, config.HOME_TIMEZONE),
                                 parse_mode=ParseMode.HTML,
                                 reply_markup=card.card_buttons(f))

    @staticmethod
    def _dep(f: dict) -> datetime | None:
        return card.parse_iso(f.get("scheduled_out") or f.get("scheduled_off"))

    async def _send_return(self, message, f: dict) -> None:
        """After an outbound flight, show its paired flight back (TR160 -> TR161).

        Scoot numbering: even numbers go out, the next odd number comes back. The return is
        only accepted if it flies the reverse route and leaves after the outbound lands, so
        a wrong match is never shown. Covers turnarounds and overnights (next-day return).
        """
        origin = (f.get("origin") or {}).get("code_iata")
        dest = (f.get("destination") or {}).get("code_iata")
        m = re.search(r"(\d+)$", f.get("ident_iata") or f.get("ident") or "")
        if not (origin and dest and m) or dest == "SIN":
            return  # only for flights going out of Singapore
        n = int(m.group(1))
        if n % 2:
            return  # Scoot rule: even numbers go out, the next odd number comes back
        lands = card.parse_iso(f.get("scheduled_in") or f.get("scheduled_on")) or self._dep(f)
        try:
            for number in (n + 1,):
                back = [x for x in await self.api.flights_by_number(f"{config.AIRLINE_ICAO}{number}")
                        if (x.get("origin") or {}).get("code_iata") == dest
                        and (x.get("destination") or {}).get("code_iata") == origin
                        and self._dep(x) and lands and self._dep(x) >= lands]
                if back:
                    await self._send_card(message, min(back, key=self._dep),
                                          title="↩️ <b>Return flight</b>\n")
                    return
            await message.reply_text(f"No return flight found for {f.get('ident_iata') or f.get('ident')}.")
        except LimitReached:
            await message.reply_text("Return flight not loaded: monthly lookup limit reached.")
        except DataUnavailable:
            await message.reply_text("Couldn't load the return flight. Try searching its number.")

    async def _send_choices(self, message, flights: list[dict], header: str,
                            same_flight: bool = False) -> None:
        for f in flights:
            await self._remember(f)
        extra = ""
        if len(flights) > MAX_CANDIDATES:
            extra = f"\nShowing the first {MAX_CANDIDATES}. Send the flight number for others."
        await message.reply_text(header + extra,
                                 reply_markup=card.candidate_buttons(flights, config.HOME_TIMEZONE,
                                                                     MAX_CANDIDATES, same_flight))

    # ---------- commands ----------
    async def cmd_start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        chat_id = update.effective_chat.id
        if not await self.storage.is_authorized(chat_id):
            code = context.args[0] if context.args else ""
            if code and hmac.compare_digest(code.encode(), config.INVITE_CODE.encode()):
                await self.storage.authorize(chat_id)
                log.info("Authorized chat %s", chat_id)
            else:
                return  # no invite code: stay silent
        await update.message.reply_text(WELCOME, parse_mode=ParseMode.HTML)

    async def cmd_help(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self._allowed(update):
            await update.message.reply_text(HELP, parse_mode=ParseMode.HTML)

    async def cmd_usage(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await self._allowed(update):
            await update.message.reply_text(await self.storage.usage_summary())

    # ---------- search ----------
    async def on_text(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._allowed(update):
            return
        # Works for typed and forwarded messages (and photo captions).
        msg = update.message
        q = parse(msg.text or msg.caption or "")
        if q.kind == "unknown":
            await msg.reply_text("I couldn't find a flight number or city in that message.\n\n" + HELP,
                                 parse_mode=ParseMode.HTML)
            return
        if q.kind == "country":
            await msg.reply_text(f"Which city in {q.label}?",
                                 reply_markup=card.city_buttons(q.cities, q.days_ahead, q.period))
            return
        await self._run_query(msg, q)

    async def _run_query(self, message, q) -> None:
        """Paid lookup for a flight number or destination; replies to `message`."""
        if not await self.storage.try_use_lookup():
            await message.reply_text(MSG_DAILY)
            return
        day = self._target_date(q.days_ahead)
        day_text = "today" if q.days_ahead == 0 else "tomorrow"
        try:
            if q.kind == "flight":
                await self._search_flight(message, q, day, day_text)
            else:
                await self._search_destination(message, q, day, day_text)
        except LimitReached:
            await message.reply_text(MSG_MONTHLY)
        except DataUnavailable:
            hint = " Check the airport code." if q.kind == "destination" else ""
            await message.reply_text("Couldn't get flight data." + hint +
                                     " Please try again in a few minutes.")

    async def _search_flight(self, message, q, day, day_text: str) -> None:
        flights = await self.api.flights_by_number(q.ident)
        scoot = [f for f in flights
                 if (f.get("operator_icao") or f.get("operator") or config.AIRLINE_ICAO)
                 == config.AIRLINE_ICAO]
        if not scoot:
            await message.reply_text(f"No Scoot flight found for {q.label}.")
            return

        def dep(f: dict) -> datetime | None:
            return card.parse_iso(f.get("scheduled_out") or f.get("scheduled_off"))

        scoot = sorted((f for f in scoot if dep(f)), key=dep)
        now = datetime.now(timezone.utc)
        before = [f for f in scoot if dep(f) <= now][-1:]   # most recent scheduled departure
        after = [f for f in scoot if dep(f) > now][:1]      # next scheduled departure

        in_window = [f for f in scoot if q.period and self._in_period(f, q.period, day)]
        note = ""
        if in_window:                                   # "160 tonight"
            picks = in_window
            header = f"{q.label} {day_text} ({PERIOD_NAME[q.period]}):"
        else:
            if q.period:
                note = f"No {q.label} in the {PERIOD_NAME[q.period]} {day_text}."
            if q.days_ahead == 0:
                picks = before + after
                header = f"{q.label} — closest to now:"
            else:
                picks = [f for f in scoot if self._local_departure_date(f) == day]
                header = f"{q.label} {day_text}:"
                if not picks:
                    picks, header = after, f"No {q.label} {day_text}. Next one:"

        if not picks:
            await message.reply_text(note or f"No upcoming or recent {q.label} found.")
        elif len(picks) == 1 and not header.startswith("No "):
            if note:
                await message.reply_text(note)
            await self._send_card(message, picks[0])
            await self._send_return(message, picks[0])
        else:
            await self._send_choices(message, picks, (note + "\n" if note else "") + header,
                                     same_flight=True)

    async def _search_destination(self, message, q, day, day_text: str) -> None:
        start = datetime.combine(day, datetime.min.time(), HOME_TZ)
        # late-night arrivals just after midnight; more for night departures (e.g. 2am to India)
        end = start + timedelta(hours=34 if q.period == "night" else 28)
        iso = lambda dt: dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        found: dict[str, dict] = {}
        for airport in q.airports:
            for f in await self.api.arrivals_to(airport, iso(start), iso(end)):
                found[f["fa_flight_id"]] = f
        flights = sorted(found.values(),
                         key=lambda f: f.get("scheduled_out") or f.get("scheduled_in") or "")
        flights, note = self._apply_period(flights, q, day, f"flights to {q.label}", day_text)
        kind = f"{PERIOD_NAME[q.period]} " if q.period and not note else ""
        if not flights:
            await message.reply_text(
                f"No upcoming Scoot flights to {q.label} {day_text}.\n"
                "Flights that have already landed aren't shown.")
        elif len(flights) == 1:
            if note:
                await message.reply_text(note)
            await self._send_card(message, flights[0])
            await self._send_return(message, flights[0])
        else:
            header = f"Scoot {kind}flights to {q.label} {day_text} — pick one:"
            await self._send_choices(message, flights, (note + "\n" if note else "") + header)

    # ---------- buttons ----------
    async def on_button(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        if not await self._allowed(update):
            await query.answer()
            return
        action, _, fid = (query.data or "").partition(":")
        chat_id = query.message.chat.id
        try:
            if action == "s":
                await self._select(query, fid)
            elif action == "r":
                await self._refresh(query, chat_id, fid)
            elif action == "p":
                await self._position(query, context, chat_id, fid)
            elif action == "c":
                await self._pick_city(query, fid)
            else:
                await query.answer()
        except LimitReached:
            await query.answer(MSG_MONTHLY, show_alert=True)
        except DataUnavailable:
            await query.answer(MSG_DOWN, show_alert=True)

    async def _edit_card(self, query, f: dict) -> None:
        await self._remember(f)
        try:
            await query.edit_message_text(card.flight_card(f, config.HOME_TIMEZONE),
                                          parse_mode=ParseMode.HTML,
                                          reply_markup=card.card_buttons(f))
        except BadRequest as e:
            if "not modified" not in str(e).lower():
                raise

    async def _select(self, query, fid: str) -> None:
        f = await self._cached(fid)
        if f is None:
            if not await self.storage.try_use_lookup():
                await query.answer(MSG_DAILY, show_alert=True)
                return
            f = await self.api.flight_by_id(fid)
        await query.answer()
        if f:
            await self._edit_card(query, f)
            await self._send_return(query.message, f)

    async def _pick_city(self, query, data: str) -> None:
        """Button from a country list. data = "<days_ahead>:<city key>"."""
        days, period, key = (data.split(":", 2) + ["", ""])[:3]
        if key not in CITY_BY_KEY:
            await query.answer()
            return
        await query.answer()
        q = destination_query(key, int(days or 0), period if period in PERIOD_HOURS else None)
        await query.edit_message_text(f"Searching Scoot flights to {q.label}…")
        await self._run_query(query.message, q)

    async def _refresh(self, query, chat_id: int, fid: str) -> None:
        if not await self.storage.try_use_lookup():
            await query.answer(MSG_DAILY, show_alert=True)
            return
        f = await self.api.flight_by_id(fid)
        if not f:
            await query.answer("This flight is no longer available.", show_alert=True)
            return
        await self._edit_card(query, f)
        await query.answer("Updated")

    @staticmethod
    def _finished(f: dict | None) -> bool:
        return bool(f and (f.get("cancelled") or card.parse_iso(f.get("actual_on") or f.get("actual_in"))))

    async def _flightaware_position(self, fid: str, f: dict | None) -> tuple[dict | None, dict | None]:
        """Second option when the free networks don't see the plane (one paid AeroAPI call).
        Returns (position, flight) with take-off / landing times updated from the same answer."""
        if self._finished(f) or not await self.storage.try_use_lookup():
            return None, f
        try:
            data = await self.api.flight_position(fid)
        except (LimitReached, DataUnavailable):
            return None, f
        f = {**(f or {}), **{k: data[k] for k in ("actual_off", "actual_on") if data.get(k)}}
        if self._finished(f):
            return None, f
        return aeroapi_position(data.get("last_position")), f

    async def _position(self, query, context: ContextTypes.DEFAULT_TYPE, chat_id: int, fid: str) -> None:
        """Show the plane on a Telegram map: free ADS-B networks first, then FlightAware,
        and if neither has a position, a Flightradar24 link."""
        await query.answer("Looking for the plane…")
        f = await self._cached(fid, max_age=None)  # flight details from the last lookup
        callsign = (f or {}).get("ident_icao") or (f or {}).get("ident") or fid.split("-")[0]
        ac = await live_position(self.client, callsign)
        if not ac:
            ac, f = await self._flightaware_position(fid, f)
        name = (f or {}).get("ident_iata") or callsign

        if ac:
            await context.bot.send_location(chat_id, latitude=ac["lat"], longitude=ac["lon"])
            reg_api = ((f or {}).get("registration") or "").replace("-", "").upper()
            reg_adsb = (ac.get("r") or "").replace("-", "").upper()
            mismatch = bool(reg_api and reg_adsb and reg_api != reg_adsb)
            await context.bot.send_message(chat_id, card.position_text(f or {"ident": name}, ac, mismatch),
                                           parse_mode=ParseMode.HTML)
            return

        reason = "No tracking source has a position for it right now. Try Flightradar24:"
        if f:
            if f.get("cancelled"):
                reason = "The flight is cancelled."
            elif card.parse_iso(f.get("actual_on") or f.get("actual_in")):
                reason = "It has already landed."
            elif not f.get("actual_off"):
                reason = "It may not have taken off yet. Tap 🔄 Refresh to check the latest status."
        await context.bot.send_message(chat_id, f"No live signal for {name} right now.\n{reason}",
                                       reply_markup=card.tracker_button({**(f or {}), "ident_icao": callsign,
                                                                         "fa_flight_id": fid}))



async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    log.exception("Unhandled error", exc_info=context.error)


def build_application(webhook: bool) -> tuple[Application, FlightBot]:
    """Telegram application with all handlers. webhook=True: no polling machinery."""
    storage = Storage(config.DATABASE_URL, config.HOME_TIMEZONE,
                      config.DAILY_GLOBAL_LOOKUP_LIMIT, config.MONTHLY_AEROAPI_CALL_LIMIT)
    bot = FlightBot(storage)
    builder = Application.builder().token(config.TELEGRAM_BOT_TOKEN)
    if webhook:
        builder = builder.updater(None)
    else:
        builder = builder.post_init(bot.start_clients).post_shutdown(bot.stop_clients)
    app = builder.build()
    app.add_handler(CommandHandler("start", bot.cmd_start))
    app.add_handler(CommandHandler("help", bot.cmd_help))
    app.add_handler(CommandHandler("usage", bot.cmd_usage))
    app.add_handler(MessageHandler((filters.TEXT | filters.CAPTION) & ~filters.COMMAND, bot.on_text))
    app.add_handler(CallbackQueryHandler(bot.on_button))
    app.add_error_handler(on_error)
    return app, bot


def setup_logging() -> None:
    logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)  # its request logs include the bot token


def main() -> None:
    """Local testing with polling. Polling and a webhook cannot run at the same time."""
    config.check(webhook=False)
    setup_logging()
    if sys.platform == "win32":  # psycopg's async mode needs this event loop on Windows
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    app, _ = build_application(webhook=False)
    log.info("Local polling started (webhook must be deleted). Press Ctrl+C to stop.")
    app.run_polling(allowed_updates=["message", "callback_query"])


if __name__ == "__main__":
    main()