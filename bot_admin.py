"""One-off setup tasks, run on your own computer.

  python bot_admin.py secrets                 make random INVITE_CODE and WEBHOOK_SECRET
  python bot_admin.py init-db                 create the tables in Neon (safe to repeat)
  python bot_admin.py set-webhook <url>       point Telegram at Vercel, e.g. https://my-bot.vercel.app
  python bot_admin.py webhook-info            check what Telegram has on record
  python bot_admin.py delete-webhook          stop the webhook (needed before local polling)
  python bot_admin.py usage                   today's lookups and this month's AeroAPI calls

Reads the same .env file as the bot. Never prints the bot token or secrets
except for `secrets`, which only generates new random values.
"""

import asyncio
import secrets
import sys
from pathlib import Path

import httpx

import config

TELEGRAM = "https://api.telegram.org/bot{token}/{method}"


def telegram(method: str, **payload) -> dict:
    if not config.TELEGRAM_BOT_TOKEN:
        sys.exit("TELEGRAM_BOT_TOKEN is not set in .env")
    r = httpx.post(TELEGRAM.format(token=config.TELEGRAM_BOT_TOKEN, method=method),
                   json=payload, timeout=20)
    data = r.json()
    if not data.get("ok"):
        sys.exit(f"Telegram refused {method}: {data.get('description')}")
    return data["result"]


def cmd_secrets() -> None:
    print("Add these to .env and to Vercel (Settings > Environment Variables):\n")
    print(f"INVITE_CODE={secrets.token_urlsafe(6)}")  # 8 random characters
    print("  (or choose your own: 6+ letters/numbers/_/-, random — not a word or name)")
    print(f"WEBHOOK_SECRET={secrets.token_urlsafe(48)}")


def cmd_init_db() -> None:
    try:
        import psycopg
    except ImportError:
        sys.exit("psycopg is not installed for this Python. Run:\n"
                 "  python -m pip install -r requirements.txt")
    if not config.DATABASE_URL:
        sys.exit("DATABASE_URL is not set in .env")
    sql = (Path(__file__).parent / "schema.sql").read_text(encoding="utf-8")
    with psycopg.connect(config.DATABASE_URL, autocommit=True, prepare_threshold=None) as conn:
        conn.execute(sql)
        tables = [r[0] for r in conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1")]
    print("Tables ready:", ", ".join(tables))


def cmd_set_webhook(base_url: str) -> None:
    issues = config.problems(webhook=True)
    if issues:
        sys.exit("Fix your .env first:\n  - " + "\n  - ".join(issues))
    base_url = base_url.rstrip("/")
    if not base_url.startswith("https://"):
        sys.exit("Use the https:// production URL from Vercel, e.g. https://my-bot.vercel.app")
    r = httpx.get(base_url + "/", timeout=30)
    if r.status_code != 200:
        sys.exit(f"{base_url}/ answered {r.status_code}. Use the production domain, not a "
                 "preview URL (previews are protected and Telegram cannot reach them).")
    telegram("setWebhook",
             url=base_url + "/api/telegram",
             secret_token=config.WEBHOOK_SECRET,
             allowed_updates=["message", "callback_query"],
             drop_pending_updates=True,
             max_connections=5)
    print("Webhook set. Telegram will now send messages to", base_url + "/api/telegram")
    cmd_webhook_info()


def cmd_webhook_info() -> None:
    info = telegram("getWebhookInfo")
    print("URL:            ", info.get("url") or "(none — not using a webhook)")
    print("Pending updates:", info.get("pending_update_count", 0))
    print("Allowed updates:", info.get("allowed_updates", "all"))
    if info.get("last_error_message"):
        print("Last error:     ", info["last_error_message"])


def cmd_delete_webhook() -> None:
    telegram("deleteWebhook", drop_pending_updates=False)
    print("Webhook removed. You can now test locally with: python bot.py")
    print("Run set-webhook again when you're done.")


def cmd_usage() -> None:
    try:
        from storage import Storage
    except ImportError:
        sys.exit("psycopg is not installed for this Python. Run:\n"
                 "  python -m pip install -r requirements.txt")
    s = Storage(config.DATABASE_URL, config.HOME_TIMEZONE,
                config.DAILY_GLOBAL_LOOKUP_LIMIT, config.MONTHLY_AEROAPI_CALL_LIMIT)
    print(asyncio.run(s.usage_summary()))


def main() -> None:
    args = sys.argv[1:]
    commands = {"secrets": cmd_secrets, "init-db": cmd_init_db, "webhook-info": cmd_webhook_info,
                "delete-webhook": cmd_delete_webhook, "usage": cmd_usage}
    if args[:1] == ["set-webhook"] and len(args) == 2:
        cmd_set_webhook(args[1])
    elif len(args) == 1 and args[0] in commands:
        if args[0] == "usage" and sys.platform == "win32":
            asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
        commands[args[0]]()
    else:
        print(__doc__)


if __name__ == "__main__":
    main()