"""Reservation Pydantic schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ReservationStatus = Literal["active", "confirmed", "expired", "cancelled"]


class ReservationCreate(BaseModel):
    product_id: str = Field(..., min_length=1, max_length=64, description="Product UUID or SKU")
    quantity: int = Field(..., gt=0, strict=True, examples=[2])
    expiry_seconds: int | None = Field(default=None, gt=0, le=86400 * 30, strict=True, examples=[900])
    notes: str = Field(default="", max_length=1000, examples=["Customer checkout hold"])


class ReservationUpdate(BaseModel):
    quantity: int | None = Field(default=None, gt=0, strict=True, examples=[3])
    status: ReservationStatus | None = Field(default=None, examples=["confirmed"])
    expiry_seconds: int | None = Field(default=None, gt=0, le=86400 * 30, strict=True)
    notes: str | None = Field(default=None, max_length=1000)


class ReservationRestoreRequest(BaseModel):
    reactivate: bool = Field(
        default=False,
        description=(
            "When false (default), restores the reservation with its safe historical status "
            "(cancelled/expired) without modifying stock. When true, attempts to re-activate "
            "a non-expired cancelled reservation if sufficient stock is available."
        ),
    )


class ReservationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    product_id: str
    user_id: str | None = None
    quantity: int
    status: str
    notes: str
    expires_at: datetime
    confirmed_at: datetime | None = None
    expired_at: datetime | None = None
    cancelled_at: datetime | None = None
    is_deleted: bool
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None = None
    retention_until: datetime | None = None
