"""Pydantic schemas for Notification Template Management APIs."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

NotificationChannel = Literal["email", "sms", "whatsapp"]


class TemplateCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=120, examples=["loan_approved"])
    channel: NotificationChannel = Field(..., examples=["email"])
    subject: str | None = Field(
        default=None,
        max_length=255,
        examples=["Loan Approved for {{shop_name}}"],
    )
    body: str = Field(
        ...,
        min_length=1,
        examples=[
            "Hello {{customer_name}}, your loan of {{loan_amount}} for {{shop_name}} "
            "has been approved. Due date: {{due_date}}."
        ],
    )
    variables: list[str] | None = Field(
        default=None,
        examples=[["customer_name", "shop_name", "loan_amount", "due_date"]],
    )
    is_active: bool = Field(default=True)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Template name must be at least 2 characters long.")
        return cleaned

    @field_validator("body")
    @classmethod
    def strip_body(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Template body must not be empty.")
        return cleaned

    @model_validator(mode="after")
    def require_subject_for_email(self) -> TemplateCreate:
        if self.channel == "email" and (self.subject is None or not self.subject.strip()):
            raise ValueError("Email templates must include a non-empty 'subject'.")
        if self.subject is not None:
            self.subject = self.subject.strip()
        return self


class TemplateUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    channel: NotificationChannel | None = None
    subject: str | None = Field(default=None, max_length=255)
    body: str | None = Field(default=None, min_length=1)
    variables: list[str] | None = None
    is_active: bool | None = None

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Template name must be at least 2 characters long.")
        return cleaned

    @field_validator("body")
    @classmethod
    def strip_body(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Template body must not be empty.")
        return cleaned


class TemplateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    channel: str
    subject: str | None = None
    body: str
    variables: list[str] = Field(default_factory=list)
    is_active: bool
    is_deleted: bool
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None = None
    retention_until: datetime | None = None
