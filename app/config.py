from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

DEFAULT_DATABASE_URL = (
    "postgresql+psycopg://postgres:postgres@localhost:5432/gaming_arena"
)
DEFAULT_GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
logger = logging.getLogger(__name__)


def normalize_database_url(raw_url: str) -> str:
    """Normalize Postgres URLs so SQLAlchemy 2.x uses psycopg 3."""
    url = raw_url.strip()
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://") :]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://") :]
    return url


def _parse_int(value: str | None, default: int) -> int:
    if value is None:
        return default
    try:
        return int(value)
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    app_name: str
    venue_name: str
    currency: str
    open_hour: int
    close_hour: int
    opening_hours_label: str
    database_url: str
    database_configured: bool
    gemini_api_key: str | None
    gemini_model: str
    gemini_base_url: str
    host: str
    port: int
    cors_origins: tuple[str, ...]
    admin_username: str
    admin_password: str | None
    session_secret: str | None
    admin_session_ttl_minutes: int
    app_env: str
    disable_docs: bool
    venue_timezone: str

    @property
    def is_openai_compatible(self) -> bool:
        normalized = self.gemini_base_url.rstrip("/").lower()
        return normalized.endswith("/openai") or "/openai/" in normalized

    @property
    def admin_login_enabled(self) -> bool:
        if not self.admin_password or not self.session_secret:
            return False
        return (
            self.app_env.lower() != "production"
            or len(self.session_secret) >= 32
        )


def load_settings() -> Settings:
    raw_db_url = os.getenv("DATABASE_URL")
    database_url = normalize_database_url(raw_db_url or DEFAULT_DATABASE_URL)

    raw_origins = os.getenv("CORS_ORIGINS", "")
    origins = tuple(
        origin.strip() for origin in raw_origins.split(",") if origin.strip()
    )

    return Settings(
        app_name=os.getenv("APP_NAME", "GamerArena"),
        venue_name=os.getenv("VENUE_NAME", "GamerArena"),
        currency="PKR",
        open_hour=13,
        close_hour=3,
        opening_hours_label="1:00 PM – 3:00 AM (venue-local time)",
        database_url=database_url,
        database_configured=bool(raw_db_url and raw_db_url.strip()),
        gemini_api_key=os.getenv("GEMINI_API_KEY") or os.getenv("API_KEY"),
        gemini_model=(
            os.getenv("GEMINI_MODEL")
            or os.getenv("MODEL")
            or DEFAULT_GEMINI_MODEL
        ),
        gemini_base_url=(
            os.getenv("GEMINI_BASE_URL")
            or os.getenv("BASE_URL")
            or DEFAULT_GEMINI_BASE_URL
        ).rstrip("/"),
        host=os.getenv("APP_HOST", "127.0.0.1"),
        port=_parse_int(os.getenv("APP_PORT"), 8000),
        cors_origins=origins,
        admin_username=os.getenv("ADMIN_USERNAME", "admin").strip() or "admin",
        admin_password=os.getenv("ADMIN_PASSWORD") or None,
        session_secret=os.getenv("SESSION_SECRET") or None,
        admin_session_ttl_minutes=max(
            5, _parse_int(os.getenv("ADMIN_SESSION_TTL_MINUTES"), 480)
        ),
        app_env=os.getenv("APP_ENV", "development").strip(),
        disable_docs=os.getenv("DISABLE_DOCS", "").strip() == "1",
        venue_timezone=os.getenv("VENUE_TIMEZONE", "Asia/Karachi").strip()
        or "Asia/Karachi",
    )


settings = load_settings()


@lru_cache(maxsize=1)
def _venue_timezone() -> ZoneInfo | None:
    try:
        return ZoneInfo(settings.venue_timezone)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        logger.warning(
            "VENUE_TIMEZONE %r is unavailable; using local server time.",
            settings.venue_timezone,
        )
        return None


def venue_now() -> datetime:
    timezone = _venue_timezone()
    return datetime.now(timezone) if timezone is not None else datetime.now().astimezone()


def venue_today() -> date:
    return venue_now().date()
