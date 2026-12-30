"""Pydantic schemas for Notification Dispatch, Status Tracking, and Notification DLQ."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

NotificationChannel = Literal["email", "sms", "whatsapp"]
NotificationStatus = Literal["queued", "processing", "sent", "failed", "retrying", "dead_letter"]


class NotificationCreate(BaseModel):
    customer_id: int = Field(..., ge=1, examples=[1])
    template_id: int = Field(..., ge=1, examples=[1])
    channel: NotificationChannel = Field(..., examples=["email"])
    variables: dict[str, Any] = Field(
        default_factory=dict,
        examples=[
            {
                "customer_name": "Rahul",
                "shop_name": "Rahul General Store",
                "loan_amount": "25000",
                "due_date": "2027-01-15",
            }
        ],
    )
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)
    max_retries: int | None = Field(default=None, ge=0, le=20, strict=True)


class NotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    customer_id: int
    template_id: int
    job_id: str | None = None
    channel: str
    recipient: str
    rendered_subject: str | None = None
    rendered_message: str
    variables: dict[str, Any] = Field(default_factory=dict)
    status: str
    retry_count: int
    max_retries: int
    provider_name: str | None = None
    provider_message_id: str | None = None
    is_simulated: bool
    error_message: str | None = None
    idempotency_key: str | None = None
    sent_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class NotificationQueuedOut(BaseModel):
    notification_id: int
    job_id: str
    customer_id: int
    template_id: int
    channel: str
    status: str
    provider_mode: str
    is_simulated: bool
    created_at: datetime


class NotificationStatusOut(BaseModel):
    notification_id: int
    job_id: str | None = None
    customer_id: int
    template_id: int
    channel: str
    status: str
    retry_count: int
    max_retries: int
    provider_name: str | None = None
    provider_message_id: str | None = None
    is_simulated: bool
    error_message: str | None = None
    sent_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class DeadLetterNotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    notification_id: int
    job_id: str | None = None
    dead_letter_job_id: str | None = None
    channel: str
    failure_reason: str
    retry_count: int
    status: str
    failed_at: datetime
    retried_at: datetime | None = None
    retried_by: str | None = None
    retried_job_id: str | None = None
    created_at: datetime
    updated_at: datetime


class DeadLetterNotificationRetryOut(BaseModel):
    dead_letter_notification_id: int
    notification_id: int
    new_job_id: str
    status: str
    retried_at: datetime
