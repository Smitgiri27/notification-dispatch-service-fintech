"""Product Pydantic schemas."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

ProductStatus = Literal["active", "inactive", "discontinued"]


class ProductCreate(BaseModel):
    sku: str = Field(..., min_length=1, max_length=128, examples=["SKU-KB-001"])
    name: str = Field(..., min_length=1, max_length=256, examples=["Mechanical Keyboard"])
    description: str = Field(default="", max_length=2000, examples=["RGB Hot-swap keyboard"])
    price: Decimal = Field(default=Decimal("0.00"), ge=0, examples=[99.99])
    total_stock: int = Field(..., ge=0, strict=True, examples=[50])
    status: ProductStatus = Field(default="active")

    @field_validator("sku", "name")
    @classmethod
    def strip_required(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field must not be empty or whitespace.")
        return cleaned


class ProductUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=256)
    description: str | None = Field(default=None, max_length=2000)
    price: Decimal | None = Field(default=None, ge=0)
    total_stock: int | None = Field(default=None, ge=0, strict=True)
    stock_delta: int | None = Field(default=None, strict=True, description="Relative stock adjustment (+/-)")
    status: ProductStatus | None = None

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Name must not be empty or whitespace.")
        return cleaned


class ProductOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    sku: str
    name: str
    description: str
    price: float
    total_stock: int
    available_stock: int
    status: str
    is_deleted: bool
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None = None
    retention_until: datetime | None = None
