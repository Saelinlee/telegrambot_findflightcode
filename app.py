"""Vercel entry point: Telegram sends each message here (webhook) and the bot replies.

Routes
  POST /api/telegram   Telegram updates (rejected unless the secret header matches)
  GET  /               health check: {"ok": true, "configured": true/false}

Security
  - Every request must carry Telegram's X-Telegram-Bot-Api-Secret-Token header with
    WEBHOOK_SECRET; anything else gets 403 before any work is done.
  - Each update ID is handled once, so Telegram's automatic re-sends cost nothing.
  - FastAPI's automatic /docs and /openapi.json pages are switched off.
"""

import asyncio
import hmac
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from telegram import Update

import config
from bot import build_application, setup_logging

setup_logging()
log = logging.getLogger("flightbot.webhook")

_problems = config.problems(webhook=True)
if _problems:
    # Fail loudly in the Vercel logs instead of answering Telegram with a broken bot.
    log.error("Settings problem: %s", "; ".join(_problems))

ptb_app, flight_bot = build_application(webhook=True)
_ready = False
_ready_lock = asyncio.Lock()


async def ensure_ready() -> None:
    """Start the Telegram client and HTTP clients once per server instance."""
    global _ready
    if _ready:
        return
    async with _ready_lock:
        if not _ready:
            await ptb_app.initialize()
            await flight_bot.start_clients(ptb_app)
            _ready = True


@asynccontextmanager
async def lifespan(_: FastAPI):
    await ensure_ready()
    yield
    await flight_bot.stop_clients(ptb_app)
    await ptb_app.shutdown()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/")
async def health() -> dict:
    # "configured" is only true/false: it never reveals which setting is missing.
    return {"ok": True, "configured": not _problems}


@app.post("/api/telegram")
async def telegram_webhook(request: Request) -> Response:
    sent = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
    if _problems:
        log.warning("Rejected update: settings problem (%s)", "; ".join(_problems))
        return Response(status_code=403)
    if not hmac.compare_digest(sent.encode(), config.WEBHOOK_SECRET.encode()):
        log.warning("Rejected update: secret header %s. WEBHOOK_SECRET on Vercel must equal the "
                    "one in .env used for set-webhook (then redeploy).",
                    "missing" if not sent else "does not match")
        return Response(status_code=403)

    try:
        data = await request.json()
    except ValueError:
        return Response(status_code=400)

    await ensure_ready()
    update = Update.de_json(data, ptb_app.bot)
    async with flight_bot.storage.session():
        if await flight_bot.storage.first_time(update.update_id):
            await ptb_app.process_update(update)
    # Always 200 once the request is genuine: errors are logged, and a non-200 would make
    # Telegram re-send the same update again and again.
    return Response(status_code=200)