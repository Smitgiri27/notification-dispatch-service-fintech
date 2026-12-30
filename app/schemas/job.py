"""Background job Pydantic schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

JobChannel = Literal["rest_api", "email", "sms", "webhook", "whatsapp"]
JobStatus = Literal["pending", "processing", "completed", "failed", "dead_letter"]


class JobCreate(BaseModel):
    job_type: str = Field(
        ...,
        min_length=1,
        max_length=100,
        examples=["email_notification"],
        description=(
            "Supported types: email_notification, sms_notification, webhook_dispatch, "
            "rest_api_sync, reservation_confirmation, inventory_expiry_sweep, "
            "inventory_audit_summary, failing_demo_task"
        ),
    )
    channel: JobChannel = Field(default="rest_api", examples=["email"])
    payload: dict[str, Any] = Field(
        default_factory=dict,
        examples=[{"to": "alice@example.com", "subject": "Order Reserved", "body": "Units held."}],
    )
    max_retries: int | None = Field(default=None, ge=0, le=20, strict=True, examples=[4])
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)

    @field_validator("job_type")
    @classmethod
    def normalize_job_type(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("job_type must not be empty.")
        return cleaned


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    job_type: str
    channel: str
    status: str
    payload: dict[str, Any]
    result: dict[str, Any] | None = None
    retry_count: int
    max_retries: int
    retry_history: list[dict[str, Any]] = Field(default_factory=list)
    last_error: str | None = None
    next_retry_at: datetime | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    failed_at: datetime | None = None
    created_by: str | None = None
    idempotency_key: str | None = None
    is_deleted: bool
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None = None
    retention_until: datetime | None = None


class JobStatusOut(BaseModel):
    """Focused job status view matching monitoring specification."""

    job_id: str
    status: str
    channel: str
    job_type: str
    retry_count: int
    max_retries: int
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None
    failed_at: datetime | None = None
    next_retry_at: datetime | None = None
    last_error: str | None = None
