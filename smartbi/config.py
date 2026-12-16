"""Central configuration for SmartBI (paths, database backend, Groq settings)."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

DATA_DIR = BASE_DIR / "data"
DB_DIR = BASE_DIR / "database"
REPORTS_DIR = Path(os.getenv("SMARTBI_REPORTS_DIR", str(BASE_DIR / "reports")))
LOG_DIR = BASE_DIR / "logs"
for _d in (DATA_DIR, DB_DIR, REPORTS_DIR, LOG_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# "auto" -> Microsoft Access when the ODBC driver is available, SQLite otherwise.
DB_BACKEND = os.getenv("SMARTBI_DB_BACKEND", "auto").strip().lower()
ACCESS_DB_PATH = Path(os.getenv("SMARTBI_ACCESS_PATH", str(DB_DIR / "smartbi.accdb")))
SQLITE_DB_PATH = Path(os.getenv("SMARTBI_SQLITE_PATH", str(DB_DIR / "smartbi.sqlite")))

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b").strip()
# Used in this order when the daily quota of the chosen model is finished (quotas are per model).
GROQ_FALLBACK_MODELS = [m.strip() for m in os.getenv(
    "GROQ_FALLBACK_MODELS", "openai/gpt-oss-20b,qwen/qwen3.8-27b").split(",") if m.strip()]

# Settings page (language, alerts, email account). The password is kept outside this file, see settings.py.
SETTINGS_PATH = Path(os.getenv("SMARTBI_SETTINGS_PATH", str(DATA_DIR / "settings.json")))
MANAGER_EMAIL = os.getenv("SMARTBI_MANAGER_EMAIL", "").strip()      # first recipient of the alerts
SMTP_PASSWORD = os.getenv("SMARTBI_SMTP_PASSWORD", "").strip()

# Safety / performance limits for the AI assistant.
MAX_RESULT_ROWS = int(os.getenv("SMARTBI_MAX_RESULT_ROWS", "500"))
MAX_SQL_RETRIES = 2

LOG_LEVEL = os.getenv("SMARTBI_LOG_LEVEL", "INFO").upper()


def setup_logging() -> None:
    """Rotating log file logs/smartbi.log (5 x 2 MB). Safe to call several times."""
    import logging
    from logging.handlers import RotatingFileHandler

    logger = logging.getLogger("smartbi")
    if logger.handlers:
        return
    handler = RotatingFileHandler(LOG_DIR / "smartbi.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s"))
    logger.addHandler(handler)
    logger.setLevel(LOG_LEVEL)
    logger.propagate = False
