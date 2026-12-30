"""Dead Letter Job ORM model."""

from __future__ import annotations

from datetime import datetime
from typing import Any
import uuid

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, SoftDeleteMixin, TimestampMixin


class DeadLetterJob(Base, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "dead_letter_jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('dead_letter', 'retried', 'resolved')",
            name="ck_dead_letter_jobs_status",
        ),
        CheckConstraint(
            "channel IN ('rest_api', 'email', 'sms', 'webhook', 'whatsapp')",
            name="ck_dead_letter_jobs_channel",
        ),
        Index("ix_dead_letter_status_channel", "status", "channel"),
        Index("ix_dead_letter_original_job_id", "original_job_id"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: str(uuid.uuid4()))
    original_job_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("jobs.id", ondelete="RESTRICT"),
        nullable=False,
    )
    job_type: Mapped[str] = mapped_column(String(100), nullable=False)
    channel: Mapped[str] = mapped_column(String(32), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    failure_reason: Mapped[str] = mapped_column(Text, nullable=False)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_retries: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    retry_history: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="dead_letter")
    failed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    retried_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    retried_by: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    retried_job_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    original_job = relationship("Job", back_populates="dead_letter_entries")
