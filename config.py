"""Load and validate settings before application modules import them."""
import os
from pathlib import Path
from zoneinfo import ZoneInfo
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")

def integer(name, default, minimum, maximum):
    value = int(os.getenv(name, str(default)))
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value

TIMEZONE = os.getenv("SCHEDULE_TIMEZONE", "Asia/Kolkata")
ZoneInfo(TIMEZONE)
SCHEDULE_HOUR = integer("SCHEDULE_HOUR", 9, 0, 23)
SCHEDULE_MINUTE = integer("SCHEDULE_MINUTE", 0, 0, 59)
LOOKBACK_DAYS = integer("LOOKBACK_DAYS", 30, 1, 3650)
MAX_TOPICS = integer("MAX_TOPICS", 50, 1, 100)
RUN_COOLDOWN = integer("RUN_COOLDOWN_SECONDS", 60, 0, 86400)
SCHEDULER_ENABLED = os.getenv("SCHEDULER_ENABLED", "true").lower() == "true"
CATCH_UP_ENABLED = os.getenv("CATCH_UP_ENABLED", "true").lower() == "true"
API_TOKEN = os.getenv("AGENT_API_TOKEN", "").strip()
DEPLOYMENT_MODE = os.getenv("DEPLOYMENT_MODE", "local")
if DEPLOYMENT_MODE not in {"local", "public"}:
    raise ValueError("DEPLOYMENT_MODE must be local or public")
if DEPLOYMENT_MODE == "public" and len(API_TOKEN) < 32:
    raise ValueError("Public deployment requires AGENT_API_TOKEN with at least 32 characters")
ALLOWED_ORIGINS = [x.strip() for x in os.getenv("ALLOWED_ORIGINS", "http://127.0.0.1:8000,http://localhost:8000").split(",") if x.strip()]
if "*" in ALLOWED_ORIGINS:
    raise ValueError("ALLOWED_ORIGINS must list explicit origins")
