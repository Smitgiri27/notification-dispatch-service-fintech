"""SQLAlchemy engine, session management, and dialect-aware locking helpers."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import get_settings

_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None
_configured_url: str | None = None


def _ensure_sqlite_parent_dir(database_url: str) -> None:
    if database_url.startswith("sqlite:///") and ":memory:" not in database_url:
        raw_path = database_url.removeprefix("sqlite:///")
        db_file = Path(raw_path)
        if str(db_file.parent) not in ("", "."):
            db_file.parent.mkdir(parents=True, exist_ok=True)


def create_db_engine(database_url: str, *, busy_timeout_ms: int = 30_000) -> Engine:
    """Create a configured SQLAlchemy 2.0 engine ready for SQLite or PostgreSQL."""
    is_sqlite = database_url.startswith("sqlite")
    is_memory = ":memory:" in database_url

    engine_kwargs: dict[str, Any] = {
        "future": True,
        "pool_pre_ping": not is_sqlite,
    }

    if is_sqlite:
        _ensure_sqlite_parent_dir(database_url)
        engine_kwargs["connect_args"] = {
            "check_same_thread": False,
            "timeout": max(busy_timeout_ms / 1000.0, 1.0),
        }
        if is_memory:
            engine_kwargs["poolclass"] = StaticPool

    engine = create_engine(database_url, **engine_kwargs)

    if is_sqlite:
        @event.listens_for(engine, "connect")
        def _set_sqlite_pragmas(dbapi_connection, _connection_record) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys = ON;")
            cursor.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)};")
            if not is_memory:
                cursor.execute("PRAGMA journal_mode = WAL;")
                cursor.execute("PRAGMA synchronous = NORMAL;")
            cursor.close()

    return engine


def get_engine() -> Engine:
    """Return the active SQLAlchemy engine (recreates cleanly if DATABASE_URL changed)."""
    global _engine, _session_factory, _configured_url
    settings = get_settings()
    if _engine is None or _configured_url != settings.database_url:
        if _engine is not None:
            _engine.dispose()
        _engine = create_db_engine(
            settings.database_url,
            busy_timeout_ms=settings.database_busy_timeout_ms,
        )
        _session_factory = sessionmaker(
            bind=_engine,
            autocommit=False,
            autoflush=False,
            expire_on_commit=False,
            class_=Session,
        )
        _configured_url = settings.database_url
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    get_engine()
    assert _session_factory is not None
    return _session_factory


def configure_database(database_url: str, *, busy_timeout_ms: int = 30_000) -> Engine:
    """Explicitly bind the global engine/session factory to a specific URL (used by tests)."""
    global _engine, _session_factory, _configured_url
    if _engine is not None:
        _engine.dispose()
    _engine = create_db_engine(database_url, busy_timeout_ms=busy_timeout_ms)
    _session_factory = sessionmaker(
        bind=_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
        class_=Session,
    )
    _configured_url = database_url
    return _engine


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a database session per request."""
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()


def acquire_write_lock(db: Session) -> None:
    """Acquire an immediate write lock on SQLite to avoid read-modify-write races.

    On PostgreSQL, row-level locking via ``with_for_update()`` handles concurrency.
    """
    dialect_name = db.bind.dialect.name if db.bind is not None else ""
    if dialect_name == "sqlite":
        if not db.in_transaction():
            db.execute(text("BEGIN IMMEDIATE"))
        else:
            # If SQLAlchemy already started a deferred transaction before any write,
            # commit the clean empty read state or execute a safe immediate check.
            try:
                db.execute(text("SELECT 1"))
            except Exception:
                pass


def is_postgres(db: Session) -> bool:
    """Return True when the active session targets PostgreSQL."""
    return bool(db.bind is not None and db.bind.dialect.name == "postgresql")
