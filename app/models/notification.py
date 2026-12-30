"""Notification ORM model tracking queued/processing/sent/failed/retrying/dead_letter status."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin


class Notification(Base, TimestampMixin):
    __tablename__ = "notifications"
    __table_args__ = (
        CheckConstraint(
            "channel IN ('email', 'sms', 'whatsapp')",
            name="ck_notifications_channel",
        ),
        CheckConstraint(
            "status IN ('queued', 'processing', 'sent', 'failed', 'retrying', 'dead_letter')",
            name="ck_notifications_status",
        ),
        CheckConstraint("retry_count >= 0", name="ck_notifications_retry_count_non_negative"),
        CheckConstraint("max_retries >= 0", name="ck_notifications_max_retries_non_negative"),
        Index("ix_notifications_channel_status", "channel", "status"),
        Index("ix_notifications_customer_status", "customer_id", "status"),
        Index("ix_notifications_status_created", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    customer_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("customers.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    template_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("notification_templates.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    job_id: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("jobs.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    channel: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    recipient: Mapped[str] = mapped_column(String(255), nullable=False)
    rendered_subject: Mapped[str | None] = mapped_column(String(255), nullable=True)
    rendered_message: Mapped[str] = mapped_column(Text, nullable=False)
    variables: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="queued", index=True)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_retries: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    provider_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    provider_message_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    is_simulated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True, unique=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    customer = relationship("Customer", back_populates="notifications")
    template = relationship("NotificationTemplate", back_populates="notifications")
    job = relationship("Job", foreign_keys=[job_id])
    dead_letter_entries = relationship("DeadLetterNotification", back_populates="notification")
