"""Application configuration loaded from environment variables."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

VALID_CHANNELS: tuple[str, ...] = ("rest_api", "email", "sms", "webhook", "whatsapp")
ChannelName = Literal["rest_api", "email", "sms", "webhook", "whatsapp"]
NOTIFICATION_CHANNELS: tuple[str, ...] = ("email", "sms", "whatsapp")
NotificationChannelName = Literal["email", "sms", "whatsapp"]

MINIMUM_RETENTION_YEARS = 7


class Settings(BaseSettings):
    """Centralized, validated runtime settings."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Application
    app_name: str = "API & Data Layer – Queue-Backed Notification Service for a Micro-Lending Startup"
    app_env: str = "development"
    app_debug: bool = False
    app_host: str = "127.0.0.1"
    app_port: int = 8000
    log_level: str = "INFO"

    # Database (SQLite default; swap to PostgreSQL URI without code changes)
    database_url: str = "sqlite:///./data/app.db"
    database_busy_timeout_ms: int = Field(default=30_000, gt=0)

    # Reservation defaults
    default_reservation_expiry_seconds: int = Field(default=900, gt=0)

    # Authentication & JWT
    jwt_secret_key: str = "dev-only-insecure-secret-change-in-production-min-32-chars"
    jwt_algorithm: str = "HS256"
    jwt_access_token_expire_minutes: int = Field(default=30, gt=0)
    jwt_refresh_token_expire_days: int = Field(default=7, gt=0)

    # Redis (optional locally; gracefully falls back to DB-backed queue & rate limiter)
    redis_url: str = "redis://localhost:6379/0"
    redis_enabled: bool = True

    # Mandatory seven-year retention policy
    retention_years: int = Field(default=MINIMUM_RETENTION_YEARS)

    # Pagination
    default_page_size: int = Field(default=10, ge=1, le=100)
    max_page_size: int = Field(default=100, ge=1, le=500)

    # Background Job Queue & Exponential Backoff
    job_max_retries: int = Field(default=5, ge=0, le=50)
    job_backoff_base_delay_seconds: float = Field(default=2.0, gt=0.0)
    job_backoff_max_delay_seconds: float = Field(default=60.0, gt=0.0)
    job_worker_poll_interval_seconds: float = Field(default=1.0, gt=0.0)
    job_expiry_sweep_interval_seconds: float = Field(default=5.0, gt=0.0)
    job_processing_timeout_seconds: int = Field(default=300, gt=0)
    job_embedded_worker: bool = True

    # Per-channel rate limiting
    rate_limit_enabled: bool = True
    rate_limit_api_limit: int = Field(default=60, ge=1)
    rate_limit_api_window_seconds: int = Field(default=60, ge=1)
    rate_limit_email_limit: int = Field(default=20, ge=1)
    rate_limit_email_window_seconds: int = Field(default=60, ge=1)
    rate_limit_sms_limit: int = Field(default=10, ge=1)
    rate_limit_sms_window_seconds: int = Field(default=60, ge=1)
    rate_limit_webhook_limit: int = Field(default=30, ge=1)
    rate_limit_webhook_window_seconds: int = Field(default=60, ge=1)
    rate_limit_whatsapp_limit: int = Field(default=15, ge=1)
    rate_limit_whatsapp_window_seconds: int = Field(default=60, ge=1)

    # Notification Provider Credentials (never hardcoded; default is safe development mock)
    notification_provider_mode: str = "mock"
    smtp_host: str = ""
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from_email: str = ""
    smtp_use_tls: bool = True

    sms_provider_api_url: str = ""
    sms_provider_api_key: str = ""
    sms_sender_id: str = ""

    whatsapp_provider_api_url: str = ""
    whatsapp_provider_api_token: str = ""
    whatsapp_phone_number_id: str = ""

    # Optional bootstrap admin user (only seeded when all three values are provided)
    bootstrap_admin_email: str = ""
    bootstrap_admin_username: str = ""
    bootstrap_admin_password: str = ""

    # CORS
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000,http://localhost:8000,http://127.0.0.1:8000"

    @field_validator("retention_years")
    @classmethod
    def enforce_minimum_retention(cls, value: int) -> int:
        if value < MINIMUM_RETENTION_YEARS:
            raise ValueError(
                f"retention_years cannot be less than {MINIMUM_RETENTION_YEARS} years "
                "due to mandatory data retention policy."
            )
        return value

    @field_validator("job_backoff_max_delay_seconds")
    @classmethod
    def validate_max_delay(cls, value: float, info) -> float:
        base = info.data.get("job_backoff_base_delay_seconds")
        if base is not None and value < base:
            raise ValueError("job_backoff_max_delay_seconds must be >= job_backoff_base_delay_seconds.")
        return value

    @property
    def cors_origin_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    def get_channel_rate_limit(self, channel: str) -> tuple[int, int]:
        """Return ``(limit, window_seconds)`` independently for a given channel."""
        mapping = {
            "rest_api": (self.rate_limit_api_limit, self.rate_limit_api_window_seconds),
            "email": (self.rate_limit_email_limit, self.rate_limit_email_window_seconds),
            "sms": (self.rate_limit_sms_limit, self.rate_limit_sms_window_seconds),
            "webhook": (self.rate_limit_webhook_limit, self.rate_limit_webhook_window_seconds),
            "whatsapp": (self.rate_limit_whatsapp_limit, self.rate_limit_whatsapp_window_seconds),
        }
        if channel not in mapping:
            raise ValueError(f"Unsupported rate-limit channel '{channel}'.")
        return mapping[channel]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached Settings instance (call ``cache_clear()`` in tests when mutating env)."""
    return Settings()
