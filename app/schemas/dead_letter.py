"""Dead letter queue Pydantic schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class DeadLetterJobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    original_job_id: str
    job_type: str
    channel: str
    payload: dict[str, Any]
    failure_reason: str
    retry_count: int
    max_retries: int
    retry_history: list[dict[str, Any]]
    status: str
    failed_at: datetime
    retried_at: datetime | None = None
    retried_by: str | None = None
    retried_job_id: str | None = None
    is_deleted: bool
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None = None
    retention_until: datetime | None = None


class DeadLetterRetryOut(BaseModel):
    dead_letter_id: str
    original_job_id: str
    new_job_id: str
    status: str
    retried_at: datetime
