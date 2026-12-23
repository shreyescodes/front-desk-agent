"""Settings, all from the environment. server/.env is read if it exists."""

import os
from collections.abc import Mapping
from pathlib import Path

from dotenv import load_dotenv
from psycopg.conninfo import make_conninfo

load_dotenv(Path(__file__).parent / ".env")

PG = os.getenv("PG", "postgresql://frontdesk:frontdesk@localhost:5433")


def database(name: str) -> str:
    """Hosts hand out one DATABASE_URL. Both databases live on that server, next to the one it names."""
    given = os.getenv("DATABASE_URL")
    return make_conninfo(given, dbname=name) if given else f"{PG}/{name}"


FRONTDESK_DB = os.getenv("FRONTDESK_DB") or database("frontdesk")
CLINIC_DB = os.getenv("CLINIC_DB") or database("clinic")
MODEL = os.getenv("OPENAI_MODEL") or "gpt-6-luna"
# GPT-6 takes tool calls here only with its reasoning switched off, which is also the fastest. A model that does
# not know this setting refuses it: leave it empty for one of those.
REASONING = os.getenv("OPENAI_REASONING", "none")


def speech(env: Mapping[str, str]) -> str:
    """Which ears and voice to use: deepgram, local or silent (server/speech.py)."""
    return env.get("SPEECH") or ("deepgram" if env.get("DEEPGRAM_API_KEY") else "local")


CLINIC_URL = os.getenv("CLINIC_URL", "http://127.0.0.1:8001")
CLINIC_TIMEOUT = float(os.getenv("CLINIC_TIMEOUT", "5"))
RECONCILE_EVERY = float(os.getenv("RECONCILE_EVERY", "3"))
# Everything in this repo is made up, so the trace keeps the caller's words. With real people, set this to 0.
KEEP_WORDS = os.getenv("KEEP_WORDS", "1") == "1"

# --- for a copy that strangers can reach (docs/deploy.md) ---

BOT_URL = os.getenv("BOT_URL", "http://127.0.0.1:7860")
# The keys in the two links. Without them there is no door: right for this machine, and tools/serve.py refuses it.
GUEST_KEY = os.getenv("GUEST_KEY", "")
OWNER_KEY = os.getenv("OWNER_KEY", "")
CALLS_AT_ONCE = int(os.getenv("CALLS_AT_ONCE", "2"))
CALLS_PER_HOUR = int(os.getenv("CALLS_PER_HOUR", "6"))  # for one visitor
DOLLARS_PER_DAY = float(os.getenv("DOLLARS_PER_DAY", "2"))
KEEP_DAYS = int(os.getenv("KEEP_DAYS", "7"))  # what visitors said
ALERT_URL = os.getenv("ALERT_URL", "")  # a Slack or Discord webhook
# A relay for sound, from Cloudflare. A bot behind somebody else's firewall cannot be reached without one.
TURN_KEY_ID = os.getenv("TURN_KEY_ID", "")
TURN_KEY_TOKEN = os.getenv("TURN_KEY_TOKEN", "")
TURN_API = os.getenv("TURN_API", "https://rtc.live.cloudflare.com/v1/turn/keys")
# Stop asking the database anything when nothing is open, so that a host can put the whole thing to sleep.
REST = os.getenv("REST", "0") == "1"
