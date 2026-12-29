from __future__ import annotations

import logging
import os
from collections.abc import Generator
from typing import Any

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import NullPool

from app.config import settings

logger = logging.getLogger(__name__)


class Base(DeclarativeBase):
    """Base class for SQLAlchemy ORM models."""


class DatabaseUnavailableError(RuntimeError):
    """Raised when the configured PostgreSQL database cannot be reached."""


def _build_engine(database_url: str) -> Engine:
    kwargs: dict[str, Any] = {"pool_pre_ping": True}
    if database_url.startswith("postgresql"):
        connect_args: dict[str, Any] = {"connect_timeout": 10}
        # Vercel opens a connection per invocation. Neon's pooled host is PgBouncer
        # in transaction mode, which cannot reuse server-side prepared statements.
        serverless = bool(os.getenv("VERCEL")) or "-pooler" in database_url
        if serverless:
            connect_args["prepare_threshold"] = None
            kwargs["poolclass"] = NullPool
        kwargs["connect_args"] = connect_args
    elif database_url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    return create_engine(database_url, **kwargs)


engine: Engine = _build_engine(settings.database_url)
SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
    expire_on_commit=False,
)


def masked_database_target(database_url: str | None = None) -> str:
    """Return a credential-free description of the database target."""
    raw = database_url or settings.database_url
    try:
        parsed = make_url(raw)
        if parsed.drivername.startswith("sqlite"):
            return f"sqlite ({parsed.database or 'memory'})"
        host = parsed.host or "localhost"
        port = f":{parsed.port}" if parsed.port else ""
        database = parsed.database or ""
        return f"postgresql://{host}{port}/{database}"
    except Exception:
        return "configured database"


def init_db(target_engine: Engine | None = None) -> tuple[bool, str]:
    """Create database tables if the database is reachable."""
    active_engine = target_engine or engine
    from app import models  # noqa: F401  (register ORM metadata)

    try:
        with active_engine.begin() as connection:
            Base.metadata.create_all(bind=connection)
            _migrate_booking_management_columns(connection)
        return True, f"Connected to {masked_database_target()}"
    except SQLAlchemyError as error:
        message = (
            f"PostgreSQL is not reachable at {masked_database_target()}. "
            "Start PostgreSQL (or run `docker compose up -d`) and verify DATABASE_URL in .env."
        )
        logger.warning("%s (%s)", message, type(error).__name__)
        return False, message


def _migrate_booking_management_columns(connection: Any) -> None:
    """Add nullable customer-management fields to databases created by older releases."""
    dialect = connection.dialect.name
    if dialect == "postgresql":
        connection.execute(
            text(
                "ALTER TABLE bookings "
                "ADD COLUMN IF NOT EXISTS management_token_hash VARCHAR(64)"
            )
        )
        connection.execute(
            text(
                "ALTER TABLE bookings "
                "ADD COLUMN IF NOT EXISTS management_token_expires_at TIMESTAMPTZ"
            )
        )
    elif dialect == "sqlite":
        columns = {
            row[1]
            for row in connection.execute(text("PRAGMA table_info(bookings)"))
        }
        if "management_token_hash" not in columns:
            connection.execute(
                text("ALTER TABLE bookings ADD COLUMN management_token_hash VARCHAR(64)")
            )
        if "management_token_expires_at" not in columns:
            connection.execute(
                text(
                    "ALTER TABLE bookings "
                    "ADD COLUMN management_token_expires_at DATETIME"
                )
            )


def check_db_health(target_engine: Engine | None = None) -> tuple[bool, str]:
    """Run a lightweight connectivity check against the database."""
    active_engine = target_engine or engine
    try:
        with active_engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return True, f"Connected to {masked_database_target()}"
    except SQLAlchemyError:
        return (
            False,
            f"PostgreSQL unreachable at {masked_database_target()}. "
            "Start PostgreSQL or check DATABASE_URL in .env.",
        )


def get_db() -> Generator[Session, None, None]:
    """Yield a database session or raise DatabaseUnavailableError."""
    session = SessionLocal()
    try:
        yield session
    except SQLAlchemyError as error:
        session.rollback()
        raise DatabaseUnavailableError(
            "PostgreSQL is currently unavailable. Start the database and verify DATABASE_URL in .env."
        ) from error
    finally:
        session.close()
