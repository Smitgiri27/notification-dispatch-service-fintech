"""FastAPI application factory, lifespan hooks, OpenAPI metadata, and route wiring."""

from __future__ import annotations

from contextlib import asynccontextmanager
import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.config import get_settings
from app.database import get_engine, get_session_factory
from app.middleware.error_handlers import register_exception_handlers
from app.middleware.rate_limiter import RestApiRateLimitMiddleware
from app.middleware.request_context import RequestContextMiddleware
from app.models.base import Base
from app.routers import audit, auth, dead_letters, jobs, monitoring, products, reservations
from app.schemas.auth import RegisterRequest
from app.services.auth_service import register_user
from app.utils.exceptions import ConflictAppError
from app.workers.job_worker import worker_instance

logger = logging.getLogger(__name__)

OPENAPI_TAGS = [
    {
        "name": "Authentication",
        "description": "Register accounts, obtain JWT access/refresh tokens, refresh tokens, and inspect the authenticated user profile.",
    },
    {
        "name": "Products",
        "description": "Create, list (paginated/filtered/sorted), update, soft-delete (7-year retention), and restore inventory products.",
    },
    {
        "name": "Reservations",
        "description": "Transaction-safe, concurrency-guarded inventory reservations with expiry, cancellation, soft delete, and safe restore.",
    },
    {
        "name": "Background Jobs",
        "description": "Enqueue persistent asynchronous jobs with independent per-channel rate limiting, status tracking, and exponential backoff.",
    },
    {
        "name": "Dead Letter Queue",
        "description": "Admin-only inspection and manual retry for background jobs that exceeded maximum retry attempts.",
    },
    {
        "name": "Audit Logs",
        "description": "Admin-only read-only access to the immutable, append-only compliance audit trail.",
    },
    {
        "name": "System Monitoring",
        "description": "Liveness probe (`/health`), readiness probe (`/ready`), and operational metrics (`/metrics`).",
    },
]

OPENAPI_DESCRIPTION = """
## Production-Ready Inventory Reservation & Background Job Processing System

### How to Authenticate (Quick Start)
1. Scroll to the **Authentication** tag group below and call `POST /auth/register` (choose `role: "admin"` to access restore, dead-letter queue, and audit endpoints).
2. Call `POST /auth/login` with your `email` and `password` to receive a JWT `access_token` and `refresh_token`.
3. Click **Authorize** at the top right and paste your `access_token` (without the `Bearer ` prefix).

### Seven-Year Data Retention
All business data (`users`, `products`, `reservations`, `jobs`, `dead_letter_jobs`, `audit_logs`) is protected from physical deletion by both application logic and database-level triggers. `DELETE` endpoints perform **soft deletion** (`deleted_at` + `retention_until = +7 years`). Admins can inspect deleted items (`include_deleted=true`) and restore them via `POST .../restore`.

### Pagination & Filtering
List endpoints accept `page`, `limit`, `offset`, `status`, `search`, `sort_by`, and `sort_order`, returning `{ "success": true, "data": [...], "pagination": { "page", "limit", "total", "total_pages" } }`.

### Background Jobs, Exponential Backoff & Dead Letter Queue
Failed jobs are retried using `delay = min(base_delay * (2 ** retry_count), max_delay)` (default: 2s, 4s, 8s, 16s...). After exceeding `max_retries`, jobs move to the **Dead Letter Queue** (`/dead-letters`) where admins can inspect and manually retry them.

### Per-Channel Rate Limiting
Independent quotas and windows apply to `rest_api`, `email`, `sms`, and `webhook`. Exceeding a channel limit returns HTTP `429` with `Retry-After` and `X-RateLimit-*` headers. Consuming one channel's quota never affects another channel.

### Consistent Error Format
All errors return:
```json
{
  "success": false,
  "error": {
    "code": "ERROR_CODE",
    "message": "Human-readable message",
    "details": []
  }
}
```
"""


def _configure_logging(level_name: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level_name.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )


def _seed_bootstrap_admin() -> None:
    settings = get_settings()
    if not (
        settings.bootstrap_admin_email
        and settings.bootstrap_admin_username
        and settings.bootstrap_admin_password
    ):
        return
    db = get_session_factory()()
    try:
        register_user(
            db,
            RegisterRequest(
                email=settings.bootstrap_admin_email,
                username=settings.bootstrap_admin_username,
                password=settings.bootstrap_admin_password,
                full_name="Bootstrap Administrator",
                role="admin",
            ),
        )
        logger.info("Seeded bootstrap admin user '%s'", settings.bootstrap_admin_username)
    except ConflictAppError:
        pass
    except Exception:
        logger.exception("Failed seeding bootstrap admin user")
    finally:
        db.close()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    _configure_logging(settings.log_level)

    # Ensure schema & retention triggers exist even when started without running alembic first.
    Base.metadata.create_all(bind=get_engine())
    _seed_bootstrap_admin()

    if settings.job_embedded_worker:
        worker_instance.start()
        logger.info("Embedded BackgroundJobWorker started.")

    try:
        yield
    finally:
        if worker_instance.is_running:
            worker_instance.stop(timeout=5.0)
            logger.info("Embedded BackgroundJobWorker stopped cleanly.")


def create_app() -> FastAPI:
    settings = get_settings()
    application = FastAPI(
        title=settings.app_name,
        version=__version__,
        description=OPENAPI_DESCRIPTION,
        openapi_tags=OPENAPI_TAGS,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        swagger_ui_parameters={
            "persistAuthorization": True,
            "displayRequestDuration": True,
            "filter": True,
            "docExpansion": "list",
            "defaultModelsExpandDepth": 1,
        },
        lifespan=lifespan,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=[
            "X-Request-ID",
            "X-Process-Time-Ms",
            "X-RateLimit-Channel",
            "X-RateLimit-Limit",
            "X-RateLimit-Remaining",
            "X-RateLimit-Reset",
            "X-RateLimit-Window",
            "X-RateLimit-Backend",
            "Retry-After",
        ],
    )
    application.add_middleware(RestApiRateLimitMiddleware)
    application.add_middleware(RequestContextMiddleware)

    register_exception_handlers(application)

    application.include_router(monitoring.router)
    application.include_router(auth.router)
    application.include_router(products.router)
    application.include_router(reservations.router)
    application.include_router(jobs.router)
    application.include_router(dead_letters.router)
    application.include_router(audit.router)

    @application.get("/", include_in_schema=False)
    def root() -> dict[str, object]:
        return {
            "success": True,
            "data": {
                "service": settings.app_name,
                "version": __version__,
                "docs": "/docs",
                "redoc": "/redoc",
                "openapi": "/openapi.json",
                "health": "/health",
            },
        }

    return application


app = create_app()
