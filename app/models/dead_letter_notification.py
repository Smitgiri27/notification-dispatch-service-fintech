"""Dead Letter Notification ORM model for permanently failed notifications."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin


class DeadLetterNotification(Base, TimestampMixin):
    __tablename__ = "dead_letter_notifications"
    __table_args__ = (
        CheckConstraint(
            "channel IN ('email', 'sms', 'whatsapp')",
            name="ck_dlq_notifications_channel",
        ),
        CheckConstraint(
            "status IN ('dead_letter', 'retried', 'resolved')",
            name="ck_dlq_notifications_status",
        ),
        Index("ix_dlq_notifications_status_channel", "status", "channel"),
        Index("ix_dlq_notifications_notification_id", "notification_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    notification_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("notifications.id", ondelete="RESTRICT"),
        nullable=False,
    )
    job_id: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("jobs.id", ondelete="SET NULL"),
        nullable=True,
    )
    dead_letter_job_id: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("dead_letter_jobs.id", ondelete="SET NULL"),
        nullable=True,
    )
    channel: Mapped[str] = mapped_column(String(20), nullable=False)
    failure_reason: Mapped[str] = mapped_column(Text, nullable=False)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="dead_letter")
    failed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    retried_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    retried_by: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    retried_job_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    notification = relationship("Notification", back_populates="dead_letter_entries")
