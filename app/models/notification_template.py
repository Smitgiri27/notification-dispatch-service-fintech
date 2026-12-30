"""Notification Template ORM model for reusable Email/SMS/WhatsApp messages."""

from __future__ import annotations

from sqlalchemy import Boolean, CheckConstraint, Index, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, SoftDeleteMixin, TimestampMixin


class NotificationTemplate(Base, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "notification_templates"
    __table_args__ = (
        CheckConstraint(
            "channel IN ('email', 'sms', 'whatsapp')",
            name="ck_notification_templates_channel",
        ),
        UniqueConstraint("name", "channel", name="uq_notification_templates_name_channel"),
        Index("ix_notification_templates_channel_active", "channel", "is_active"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    channel: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    subject: Mapped[str | None] = mapped_column(String(255), nullable=True)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    variables: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)

    notifications = relationship("Notification", back_populates="template")
