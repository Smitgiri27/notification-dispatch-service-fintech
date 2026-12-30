"""Shared declarative base, mixins, and database-level retention triggers."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Engine, event, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.utils.time_utils import utc_now


class Base(DeclarativeBase):
    """Base class for all SQLAlchemy ORM models."""


class TimestampMixin:
    """Standard UTC created_at / updated_at columns."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        index=True,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        onupdate=utc_now,
    )


class SoftDeleteMixin:
    """Mandatory soft-deletion and seven-year retention columns."""

    is_deleted: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        index=True,
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        default=None,
        index=True,
    )
    retention_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        default=None,
    )


SQLITE_RETENTION_TRIGGER_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TRIGGER IF NOT EXISTS prevent_users_hard_delete
    BEFORE DELETE ON users
    BEGIN
        SELECT RAISE(ABORT, 'Hard deletion of users is prohibited by 7-year retention policy');
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS prevent_products_hard_delete
    BEFORE DELETE ON products
    BEGIN
        SELECT RAISE(ABORT, 'Hard deletion of products is prohibited by 7-year retention policy');
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS prevent_reservations_hard_delete
    BEFORE DELETE ON reservations
    BEGIN
        SELECT RAISE(ABORT, 'Hard deletion of reservations is prohibited by 7-year retention policy');
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS prevent_jobs_hard_delete
    BEFORE DELETE ON jobs
    BEGIN
        SELECT RAISE(ABORT, 'Hard deletion of jobs is prohibited by 7-year retention policy');
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS prevent_dead_letter_jobs_hard_delete
    BEFORE DELETE ON dead_letter_jobs
    BEGIN
        SELECT RAISE(ABORT, 'Hard deletion of dead_letter_jobs is prohibited by 7-year retention policy');
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS prevent_customers_hard_delete
    BEFORE DELETE ON customers
    BEGIN
        SELECT RAISE(ABORT, 'Hard deletion of customers is prohibited by 7-year retention policy');
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS prevent_notification_templates_hard_delete
    BEFORE DELETE ON notification_templates
    BEGIN
        SELECT RAISE(ABORT, 'Hard deletion of notification_templates is prohibited by 7-year retention policy');
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS prevent_audit_logs_update
    BEFORE UPDATE ON audit_logs
    BEGIN
        SELECT RAISE(ABORT, 'audit_logs is append-only; UPDATE is prohibited');
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS prevent_audit_logs_delete
    BEFORE DELETE ON audit_logs
    BEGIN
        SELECT RAISE(ABORT, 'audit_logs is append-only; DELETE is prohibited');
    END;
    """,
)


def install_sqlite_retention_triggers(engine: Engine) -> None:
    """Install database-level retention and audit-immutability triggers on SQLite."""
    if engine.dialect.name != "sqlite":
        return
    with engine.begin() as conn:
        for statement in SQLITE_RETENTION_TRIGGER_STATEMENTS:
            conn.execute(text(statement))


def ensure_retention_on_create(target, connection, **_kw) -> None:
    """Automatically attach retention triggers whenever SQLite metadata.create_all runs."""
    if connection.dialect.name == "sqlite":
        for statement in SQLITE_RETENTION_TRIGGER_STATEMENTS:
            connection.execute(text(statement))


event.listen(Base.metadata, "after_create", ensure_retention_on_create)
