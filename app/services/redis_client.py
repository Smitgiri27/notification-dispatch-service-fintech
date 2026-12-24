"""Lazy Redis client with graceful fallback when Redis is unavailable."""

from __future__ import annotations

import logging
import time
from typing import Any

import redis

from app.config import get_settings

logger = logging.getLogger(__name__)

_JOB_QUEUE_KEY = "reservation_system:job_queue"


class RedisManager:
    """Thread-safe wrapper around ``redis.Redis`` with circuit-breaker retry cooldown."""

    def __init__(self) -> None:
        self._client: redis.Redis | None = None
        self._configured_url: str | None = None
        self._last_failure_at: float = 0.0
        self._retry_cooldown_seconds: float = 5.0

    def reset(self) -> None:
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                pass
        self._client = None
        self._configured_url = None
        self._last_failure_at = 0.0

    def set_client(self, client: redis.Redis | None) -> None:
        """Inject a mock or custom Redis client (useful in automated tests)."""
        self._client = client
        self._configured_url = "__injected__"
        self._last_failure_at = 0.0

    def get_client(self) -> redis.Redis | None:
        """Return a healthy Redis client if enabled and reachable, else ``None``."""
        settings = get_settings()
        if not settings.redis_enabled:
            return None

        if self._configured_url == "__injected__":
            return self._client

        now = time.monotonic()
        if self._client is None and self._last_failure_at > 0:
            if (now - self._last_failure_at) < self._retry_cooldown_seconds:
                return None

        if self._client is None or self._configured_url != settings.redis_url:
            try:
                client = redis.Redis.from_url(
                    settings.redis_url,
                    decode_responses=True,
                    socket_connect_timeout=0.5,
                    socket_timeout=0.5,
                )
                client.ping()
                self._client = client
                self._configured_url = settings.redis_url
                self._last_failure_at = 0.0
                logger.info("Connected to Redis at %s", settings.redis_url)
            except Exception as exc:
                self._client = None
                self._configured_url = None
                self._last_failure_at = now
                logger.debug("Redis unavailable (%s); falling back to database backend.", exc)
                return None

        return self._client

    def mark_failure(self) -> None:
        if self._configured_url != "__injected__":
            self._client = None
            self._last_failure_at = time.monotonic()

    def push_job(self, job_id: str) -> bool:
        """Push a job ID onto the Redis queue list (non-fatal if Redis is down)."""
        client = self.get_client()
        if client is None:
            return False
        try:
            client.rpush(_JOB_QUEUE_KEY, job_id)
            return True
        except Exception as exc:
            logger.debug("Redis rpush failed for job=%s: %s", job_id, exc)
            self.mark_failure()
            return False

    def pop_job(self) -> str | None:
        """Pop a job ID from Redis queue if available."""
        client = self.get_client()
        if client is None:
            return None
        try:
            value = client.lpop(_JOB_QUEUE_KEY)
            return str(value) if value else None
        except Exception as exc:
            logger.debug("Redis lpop failed: %s", exc)
            self.mark_failure()
            return None

    def health_check(self) -> dict[str, Any]:
        """Return structured health information for readiness checks."""
        settings = get_settings()
        if not settings.redis_enabled:
            return {"status": "disabled", "backend": "database_fallback"}
        client = self.get_client()
        if client is None:
            return {"status": "unavailable", "backend": "database_fallback"}
        try:
            pong = client.ping()
            return {"status": "connected" if pong else "unavailable", "backend": "redis"}
        except Exception as exc:
            self.mark_failure()
            return {"status": "unavailable", "backend": "database_fallback", "error": str(exc)}


redis_manager = RedisManager()
