"""Rate Limit Record ORM model (persistent fallback when Redis is unavailable)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class RateLimitRecord(Base, TimestampMixin):
    __tablename__ = "rate_limit_records"
    __table_args__ = (
        UniqueConstraint(
            "channel",
            "subject_key",
            "window_start",
            name="uq_rate_limit_channel_subject_window",
        ),
        Index("ix_rate_limit_channel_expires", "channel", "expires_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    channel: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    subject_key: Mapped[str] = mapped_column(String(200), nullable=False)
    window_start: Mapped[int] = mapped_column(Integer, nullable=False)
    window_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    request_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
