"""Pydantic schemas for Customer Management APIs."""

from __future__ import annotations

from datetime import datetime
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

NotificationChannel = Literal["email", "sms", "whatsapp"]
AccountStatus = Literal["active", "inactive", "suspended"]

_PHONE_PATTERN = re.compile(r"^\+?[0-9][0-9\-\s]{6,20}$")


def _validate_phone(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if not _PHONE_PATTERN.fullmatch(cleaned):
        raise ValueError("Phone number must contain 7-21 digits (optional leading +, spaces, or hyphens).")
    return cleaned


class CustomerCreate(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=200, examples=["Rahul Sharma"])
    shop_name: str = Field(..., min_length=2, max_length=200, examples=["Rahul General Store"])
    email: EmailStr = Field(..., examples=["rahul@rahulstore.example"])
    mobile_number: str = Field(..., min_length=7, max_length=32, examples=["+919876543210"])
    whatsapp_number: str | None = Field(default=None, max_length=32, examples=["+919876543210"])
    preferred_channel: NotificationChannel = Field(default="email", examples=["email"])
    account_status: AccountStatus = Field(default="active", examples=["active"])

    @field_validator("full_name", "shop_name")
    @classmethod
    def strip_required_text(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Must be at least 2 characters long.")
        return cleaned

    @field_validator("mobile_number")
    @classmethod
    def validate_mobile(cls, value: str) -> str:
        validated = _validate_phone(value)
        if not validated:
            raise ValueError("mobile_number is required.")
        return validated

    @field_validator("whatsapp_number")
    @classmethod
    def validate_whatsapp(cls, value: str | None) -> str | None:
        return _validate_phone(value)


class CustomerUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=200)
    shop_name: str | None = Field(default=None, min_length=2, max_length=200)
    email: EmailStr | None = None
    mobile_number: str | None = Field(default=None, min_length=7, max_length=32)
    whatsapp_number: str | None = Field(default=None, max_length=32)
    preferred_channel: NotificationChannel | None = None
    account_status: AccountStatus | None = None

    @field_validator("full_name", "shop_name")
    @classmethod
    def strip_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Must be at least 2 characters long.")
        return cleaned

    @field_validator("mobile_number", "whatsapp_number")
    @classmethod
    def validate_optional_phone(cls, value: str | None) -> str | None:
        return _validate_phone(value)


class CustomerOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    full_name: str
    shop_name: str
    email: str
    mobile_number: str
    whatsapp_number: str | None = None
    preferred_channel: str
    account_status: str
    is_deleted: bool
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None = None
    retention_until: datetime | None = None
