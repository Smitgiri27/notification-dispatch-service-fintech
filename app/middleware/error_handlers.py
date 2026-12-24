"""Global exception handlers guaranteeing a single consistent JSON error envelope."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.utils.exceptions import AppException

logger = logging.getLogger(__name__)


def build_error_payload(
    *,
    code: str,
    message: str,
    details: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "success": False,
        "error": {
            "code": code,
            "message": message,
            "details": details or [],
        },
    }


def _http_code_from_status(status_code: int) -> str:
    mapping = {
        400: "BAD_REQUEST",
        401: "UNAUTHORIZED",
        403: "FORBIDDEN",
        404: "NOT_FOUND",
        405: "METHOD_NOT_ALLOWED",
        409: "CONFLICT",
        422: "VALIDATION_ERROR",
        429: "RATE_LIMIT_EXCEEDED",
        500: "INTERNAL_SERVER_ERROR",
        503: "SERVICE_UNAVAILABLE",
    }
    return mapping.get(status_code, f"HTTP_{status_code}")


def register_exception_handlers(app: FastAPI) -> None:
    """Register all exception handlers on the FastAPI instance."""

    @app.exception_handler(AppException)
    async def handle_app_exception(_request: Request, exc: AppException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=build_error_payload(code=exc.code, message=exc.message, details=exc.details),
            headers=exc.headers or None,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_exception(_request: Request, exc: RequestValidationError) -> JSONResponse:
        details: list[dict[str, Any]] = []
        for err in exc.errors():
            loc = ".".join(str(part) for part in err.get("loc", []) if part != "body")
            details.append(
                {
                    "field": loc or None,
                    "message": err.get("msg", "Invalid value"),
                    "type": err.get("type"),
                }
            )
        return JSONResponse(
            status_code=422,
            content=build_error_payload(
                code="VALIDATION_ERROR",
                message="Invalid request data",
                details=details,
            ),
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        message = str(exc.detail) if exc.detail else "Request failed"
        return JSONResponse(
            status_code=exc.status_code,
            content=build_error_payload(
                code=_http_code_from_status(exc.status_code),
                message=message,
                details=[],
            ),
            headers=getattr(exc, "headers", None),
        )

    @app.exception_handler(IntegrityError)
    async def handle_integrity_error(_request: Request, exc: IntegrityError) -> JSONResponse:
        raw_message = str(getattr(exc, "orig", exc))
        lowered = raw_message.lower()
        if "prohibited" in lowered or "append-only" in lowered:
            return JSONResponse(
                status_code=403,
                content=build_error_payload(
                    code="RETENTION_POLICY_VIOLATION",
                    message="Permanent deletion or mutation is prohibited by the seven-year retention policy.",
                    details=[],
                ),
            )
        if "unique" in lowered or "duplicate" in lowered:
            return JSONResponse(
                status_code=409,
                content=build_error_payload(
                    code="DUPLICATE_RECORD",
                    message="A record with the same unique identifier already exists.",
                    details=[],
                ),
            )
        logger.warning("Database integrity error: %s", raw_message)
        return JSONResponse(
            status_code=409,
            content=build_error_payload(
                code="DATABASE_CONSTRAINT_ERROR",
                message="Database constraint violation.",
                details=[],
            ),
        )

    @app.exception_handler(SQLAlchemyError)
    async def handle_sqlalchemy_error(_request: Request, exc: SQLAlchemyError) -> JSONResponse:
        logger.exception("Unhandled SQLAlchemy error: %s", exc)
        return JSONResponse(
            status_code=500,
            content=build_error_payload(
                code="DATABASE_ERROR",
                message="A database error occurred while processing the request.",
                details=[],
            ),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled application error: %s", exc)
        return JSONResponse(
            status_code=500,
            content=build_error_payload(
                code="INTERNAL_SERVER_ERROR",
                message="An unexpected internal server error occurred.",
                details=[],
            ),
        )
