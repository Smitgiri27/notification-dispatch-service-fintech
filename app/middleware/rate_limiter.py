"""Independent per-channel rate limiter backed by Redis with SQLite/PostgreSQL fallback."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import logging
import math
import time

from fastapi import Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.middleware.base import BaseHTTPMiddleware

from app.config import get_settings
from app.database import get_session_factory
from app.middleware.error_handlers import build_error_payload
from app.models.rate_limit import RateLimitRecord
from app.services.redis_client import redis_manager
from app.utils.exceptions import RateLimitExceededAppError

logger = logging.getLogger(__name__)

# Paths excluded from REST API rate limiting so docs and probes stay responsive.
_EXCLUDED_PATHS: frozenset[str] = frozenset(
    {
        "/health",
        "/ready",
        "/metrics",
        "/docs",
        "/redoc",
        "/openapi.json",
        "/favicon.ico",
    }
)


@dataclass(frozen=True)
class RateLimitResult:
    channel: str
    allowed: bool
    limit: int
    remaining: int
    reset_at: int
    retry_after: int
    window_seconds: int
    backend: str

    def to_headers(self) -> dict[str, str]:
        headers = {
            "X-RateLimit-Channel": self.channel,
            "X-RateLimit-Limit": str(self.limit),
            "X-RateLimit-Remaining": str(max(self.remaining, 0)),
            "X-RateLimit-Reset": str(self.reset_at),
            "X-RateLimit-Window": str(self.window_seconds),
            "X-RateLimit-Backend": self.backend,
        }
        if not self.allowed:
            headers["Retry-After"] = str(max(self.retry_after, 1))
        return headers


class ChannelRateLimiter:
    """Independent fixed-window rate limiter per channel (rest_api, email, sms, webhook)."""

    def active_backend(self) -> str:
        return "redis" if redis_manager.get_client() is not None else "database"

    def check_and_increment(
        self,
        *,
        channel: str,
        subject: str = "global",
        db: Session | None = None,
        now_ts: float | None = None,
    ) -> RateLimitResult:
        """Consume 1 unit from ``channel``'s independent quota for ``subject``."""
        settings = get_settings()
        limit, window_seconds = settings.get_channel_rate_limit(channel)
        current_ts = time.time() if now_ts is None else now_ts
        window_start = int(current_ts // window_seconds) * window_seconds
        reset_at = window_start + window_seconds
        retry_after = max(1, int(math.ceil(reset_at - current_ts)))

        if not settings.rate_limit_enabled:
            return RateLimitResult(
                channel=channel,
                allowed=True,
                limit=limit,
                remaining=limit,
                reset_at=reset_at,
                retry_after=0,
                window_seconds=window_seconds,
                backend="disabled",
            )

        # Primary backend: Redis atomic counter scoped strictly to channel + subject + window.
        redis_client = redis_manager.get_client()
        if redis_client is not None:
            redis_key = f"ratelimit:{channel}:{subject}:{window_start}"
            try:
                pipe = redis_client.pipeline()
                pipe.incr(redis_key, 1)
                pipe.expire(redis_key, window_seconds + 2)
                count, _ = pipe.execute()
                count_int = int(count)
                allowed = count_int <= limit
                return RateLimitResult(
                    channel=channel,
                    allowed=allowed,
                    limit=limit,
                    remaining=max(limit - count_int, 0),
                    reset_at=reset_at,
                    retry_after=0 if allowed else retry_after,
                    window_seconds=window_seconds,
                    backend="redis",
                )
            except Exception as exc:
                logger.debug("Redis rate-limiter fallback triggered for channel=%s: %s", channel, exc)
                redis_manager.mark_failure()

        # Fallback backend: persistent RateLimitRecord table in SQLite / PostgreSQL.
        owns_session = db is None
        session = get_session_factory()() if owns_session else db
        assert session is not None
        try:
            count_int = self._increment_db_counter(
                session,
                channel=channel,
                subject=subject,
                window_start=window_start,
                window_seconds=window_seconds,
                reset_at=reset_at,
            )
            allowed = count_int <= limit
            return RateLimitResult(
                channel=channel,
                allowed=allowed,
                limit=limit,
                remaining=max(limit - count_int, 0),
                reset_at=reset_at,
                retry_after=0 if allowed else retry_after,
                window_seconds=window_seconds,
                backend="database",
            )
        finally:
            if owns_session:
                session.close()

    def _increment_db_counter(
        self,
        db: Session,
        *,
        channel: str,
        subject: str,
        window_start: int,
        window_seconds: int,
        reset_at: int,
    ) -> int:
        expires_at = datetime.fromtimestamp(reset_at, tz=timezone.utc)
        for _attempt in range(3):
            stmt = select(RateLimitRecord).where(
                RateLimitRecord.channel == channel,
                RateLimitRecord.subject_key == subject,
                RateLimitRecord.window_start == window_start,
            )
            record = db.execute(stmt).scalar_one_or_none()
            if record is not None:
                record.request_count += 1
                db.commit()
                return int(record.request_count)
            record = RateLimitRecord(
                channel=channel,
                subject_key=subject,
                window_start=window_start,
                window_seconds=window_seconds,
                request_count=1,
                expires_at=expires_at,
            )
            db.add(record)
            try:
                db.commit()
                return 1
            except IntegrityError:
                db.rollback()
        # Final safe read if concurrent writers collided repeatedly
        record = db.execute(
            select(RateLimitRecord).where(
                RateLimitRecord.channel == channel,
                RateLimitRecord.subject_key == subject,
                RateLimitRecord.window_start == window_start,
            )
        ).scalar_one()
        record.request_count += 1
        db.commit()
        return int(record.request_count)

    def enforce(
        self,
        *,
        channel: str,
        subject: str = "global",
        db: Session | None = None,
    ) -> RateLimitResult:
        """Check quota and raise HTTP 429 ``RateLimitExceededAppError`` if exceeded."""
        result = self.check_and_increment(channel=channel, subject=subject, db=db)
        if not result.allowed:
            raise RateLimitExceededAppError(
                f"Rate limit exceeded for channel '{channel}'. Retry after {result.retry_after} seconds.",
                channel=channel,
                retry_after=result.retry_after,
                limit=result.limit,
                window_seconds=result.window_seconds,
                reset_at=result.reset_at,
            )
        return result


rate_limiter = ChannelRateLimiter()


class RestApiRateLimitMiddleware(BaseHTTPMiddleware):
    """Applies independent ``rest_api`` rate limiting to REST endpoints.

    ``POST /jobs`` is validated against its own target job channel inside the
    jobs router so email/sms/webhook quotas remain strictly independent from
    ``rest_api`` usage.
    """

    async def dispatch(self, request: Request, call_next):
        path = request.url.path.rstrip("/") or "/"
        if path in _EXCLUDED_PATHS or path.startswith("/docs") or path.startswith("/redoc"):
            return await call_next(request)

        # Let POST /jobs and POST /notifications enforce their own independent channel quotas
        # (email/sms/whatsapp/webhook/rest_api).
        if request.method == "POST" and path in ("/jobs", "/notifications"):
            return await call_next(request)

        client_host = request.client.host if request.client else "unknown"
        result = rate_limiter.check_and_increment(channel="rest_api", subject=client_host)
        if not result.allowed:
            return JSONResponse(
                status_code=429,
                content=build_error_payload(
                    code="RATE_LIMIT_EXCEEDED",
                    message=(
                        f"Rate limit exceeded for channel 'rest_api'. "
                        f"Retry after {result.retry_after} seconds."
                    ),
                    details=[
                        {
                            "channel": result.channel,
                            "limit": result.limit,
                            "window_seconds": result.window_seconds,
                            "retry_after_seconds": result.retry_after,
                        }
                    ],
                ),
                headers=result.to_headers(),
            )

        response = await call_next(request)
        for header, value in result.to_headers().items():
            response.headers[header] = value
        return response
