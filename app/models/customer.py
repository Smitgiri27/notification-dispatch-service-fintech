"""Customer ORM model for micro-lending shop owners."""

from __future__ import annotations

from sqlalchemy import CheckConstraint, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, SoftDeleteMixin, TimestampMixin


class Customer(Base, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "customers"
    __table_args__ = (
        CheckConstraint(
            "preferred_channel IN ('email', 'sms', 'whatsapp')",
            name="ck_customers_preferred_channel",
        ),
        CheckConstraint(
            "account_status IN ('active', 'inactive', 'suspended')",
            name="ck_customers_account_status",
        ),
        Index("ix_customers_status_active", "account_status", "is_deleted"),
        Index("ix_customers_preferred_channel", "preferred_channel"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    shop_name: Mapped[str] = mapped_column(String(200), nullable=False)
    email: Mapped[str] = mapped_column(String(255), nullable=False, unique=True, index=True)
    mobile_number: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    whatsapp_number: Mapped[str | None] = mapped_column(String(32), nullable=True)
    preferred_channel: Mapped[str] = mapped_column(String(20), nullable=False, default="email")
    account_status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")

    notifications = relationship("Notification", back_populates="customer")
