"""Settings, read from environment variables (Vercel) or a local .env file (your computer)."""

import os
import re
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def _load_env_file() -> None:
    """Local development only. On Vercel, set variables in Project Settings instead."""
    path = BASE_DIR / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


_load_env_file()

# --- Secrets ---
AEROAPI_KEY = os.environ.get("AEROAPI_KEY", "")
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
INVITE_CODE = os.environ.get("INVITE_CODE", "")
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "")
DATABASE_URL = os.environ.get("DATABASE_URL", "")

# --- Limits ---
REFRESH_COOLDOWN_SEC = _int("REFRESH_COOLDOWN_SEC", 300)
DAILY_GLOBAL_LOOKUP_LIMIT = _int("DAILY_GLOBAL_LOOKUP_LIMIT", 50)
MONTHLY_AEROAPI_CALL_LIMIT = _int("MONTHLY_AEROAPI_CALL_LIMIT", 600)

# --- Defaults ---
AIRLINE_IATA = os.environ.get("AIRLINE_IATA", "TR")
AIRLINE_ICAO = os.environ.get("AIRLINE_ICAO", "TGW")
HOME_TIMEZONE = os.environ.get("HOME_TIMEZONE", "Asia/Singapore")

_SAFE = re.compile(r"[A-Za-z0-9_-]+")


def problems(webhook: bool) -> list[str]:
    """What is missing or unsafe. webhook=True adds the checks needed on Vercel."""
    issues = []
    required = [("AEROAPI_KEY", AEROAPI_KEY), ("TELEGRAM_BOT_TOKEN", TELEGRAM_BOT_TOKEN),
                ("INVITE_CODE", INVITE_CODE), ("DATABASE_URL", DATABASE_URL)]
    if webhook:
        required.append(("WEBHOOK_SECRET", WEBHOOK_SECRET))
    for name, value in required:
        if not value or value.startswith(("paste-", "pick-")):
            issues.append(f"{name} is not set")
    if INVITE_CODE and not (16 <= len(INVITE_CODE) <= 64 and _SAFE.fullmatch(INVITE_CODE)):
        issues.append("INVITE_CODE must be 16-64 characters: letters, numbers, _ or - "
                      "(run: python bot_admin.py secrets)")
    if webhook and WEBHOOK_SECRET and not (32 <= len(WEBHOOK_SECRET) <= 256 and _SAFE.fullmatch(WEBHOOK_SECRET)):
        issues.append("WEBHOOK_SECRET must be 32-256 characters: letters, numbers, _ or - "
                      "(run: python bot_admin.py secrets)")
    local_db = any(h in DATABASE_URL for h in ("@localhost", "@127.0.0.1"))
    if DATABASE_URL and not local_db and "sslmode=require" not in DATABASE_URL:
        issues.append("DATABASE_URL should end with ?sslmode=require (copy it from Neon)")
    return issues


def check(webhook: bool = False) -> None:
    issues = problems(webhook)
    if issues:
        raise SystemExit("Fix your settings:\n  - " + "\n  - ".join(issues))
