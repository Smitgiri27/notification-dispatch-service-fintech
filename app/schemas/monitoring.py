"""System monitoring schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel


class HealthOut(BaseModel):
    status: str
    app: str
    version: str
    timestamp: datetime


class ReadinessOut(BaseModel):
    status: str
    database: dict[str, Any]
    redis: dict[str, Any]
    worker: dict[str, Any]
    timestamp: datetime


class MetricsOut(BaseModel):
    timestamp: datetime
    jobs: dict[str, int]
    jobs_by_channel: dict[str, int]
    dead_letter_jobs: int
    products: dict[str, int]
    reservations: dict[str, int]
    audit_logs_total: int
    rate_limit_backend: str
    channel_rate_limits: dict[str, dict[str, int]]
    retention_policy_years: int
