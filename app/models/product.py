"""Product ORM model."""

from __future__ import annotations

import uuid

from sqlalchemy import CheckConstraint, Index, Integer, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, SoftDeleteMixin, TimestampMixin


class Product(Base, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "products"
    __table_args__ = (
        CheckConstraint("total_stock >= 0", name="ck_products_total_stock_non_negative"),
        CheckConstraint(
            "available_stock >= 0 AND available_stock <= total_stock",
            name="ck_products_available_stock_bounds",
        ),
        CheckConstraint("price >= 0", name="ck_products_price_non_negative"),
        CheckConstraint("status IN ('active', 'inactive', 'discontinued')", name="ck_products_status"),
        Index("ix_products_status_deleted", "status", "is_deleted"),
        Index("ix_products_name", "name"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: str(uuid.uuid4()))
    sku: Mapped[str] = mapped_column(String(128), nullable=False, unique=True, index=True)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    price: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False, default=0.0)
    total_stock: Mapped[int] = mapped_column(Integer, nullable=False)
    available_stock: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")

    reservations = relationship("Reservation", back_populates="product")
