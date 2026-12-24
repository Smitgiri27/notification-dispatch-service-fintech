"""Structured application exceptions mapped to consistent JSON error responses."""

from __future__ import annotations

from typing import Any


class AppException(Exception):
    """Base exception carrying a stable error code, HTTP status, and details list."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "APPLICATION_ERROR",
        status_code: int = 400,
        details: list[dict[str, Any]] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code
        self.details = details or []
        self.headers = headers or {}


class ValidationAppError(AppException):
    def __init__(self, message: str, details: list[dict[str, Any]] | None = None) -> None:
        super().__init__(message, code="VALIDATION_ERROR", status_code=422, details=details)


class NotFoundAppError(AppException):
    def __init__(self, message: str, code: str = "NOT_FOUND") -> None:
        super().__init__(message, code=code, status_code=404)


class ConflictAppError(AppException):
    def __init__(self, message: str, code: str = "CONFLICT") -> None:
        super().__init__(message, code=code, status_code=409)


class InsufficientStockAppError(AppException):
    def __init__(self, message: str) -> None:
        super().__init__(message, code="INSUFFICIENT_STOCK", status_code=409)


class InvalidStateAppError(AppException):
    def __init__(self, message: str) -> None:
        super().__init__(message, code="INVALID_STATE", status_code=409)


class RetentionPolicyViolationError(AppException):
    def __init__(self, message: str) -> None:
        super().__init__(message, code="RETENTION_POLICY_VIOLATION", status_code=403)


class UnauthorizedAppError(AppException):
    def __init__(self, message: str = "Authentication required", code: str = "UNAUTHORIZED") -> None:
        super().__init__(
            message,
            code=code,
            status_code=401,
            headers={"WWW-Authenticate": "Bearer"},
        )


class ForbiddenAppError(AppException):
    def __init__(self, message: str = "Insufficient permissions", code: str = "FORBIDDEN") -> None:
        super().__init__(message, code=code, status_code=403)


class RateLimitExceededAppError(AppException):
    def __init__(
        self,
        message: str,
        *,
        channel: str,
        retry_after: int,
        limit: int,
        window_seconds: int,
        reset_at: int,
    ) -> None:
        super().__init__(
            message,
            code="RATE_LIMIT_EXCEEDED",
            status_code=429,
            details=[
                {
                    "channel": channel,
                    "limit": limit,
                    "window_seconds": window_seconds,
                    "retry_after_seconds": retry_after,
                }
            ],
            headers={
                "Retry-After": str(retry_after),
                "X-RateLimit-Channel": channel,
                "X-RateLimit-Limit": str(limit),
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": str(reset_at),
                "X-RateLimit-Window": str(window_seconds),
            },
        )


class DatabaseAppError(AppException):
    def __init__(self, message: str = "Database operation failed") -> None:
        super().__init__(message, code="DATABASE_ERROR", status_code=500)


class JobProcessingAppError(AppException):
    def __init__(self, message: str, details: list[dict[str, Any]] | None = None) -> None:
        super().__init__(message, code="JOB_PROCESSING_ERROR", status_code=500, details=details)
