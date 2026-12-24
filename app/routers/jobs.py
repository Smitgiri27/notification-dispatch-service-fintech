"""Background job queue REST endpoints with independent per-channel rate limiting."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.authentication.dependencies import get_current_user
from app.database import get_db
from app.middleware.rate_limiter import rate_limiter
from app.models.user import User
from app.schemas.common import ApiResponse, ErrorResponse, PaginatedResponse
from app.schemas.job import JobCreate, JobOut, JobStatusOut
from app.services import job_service
from app.utils.pagination import build_pagination_meta, resolve_pagination

router = APIRouter(prefix="/jobs", tags=["Background Jobs"])


@router.post(
    "",
    response_model=ApiResponse[JobOut],
    status_code=status.HTTP_202_ACCEPTED,
    summary="Enqueue an asynchronous background job",
    responses={
        401: {"model": ErrorResponse},
        409: {"model": ErrorResponse, "description": "Duplicate idempotency_key"},
        422: {"model": ErrorResponse},
        429: {"model": ErrorResponse, "description": "Channel rate limit exceeded (Retry-After header set)"},
    },
)
def create_job(
    payload: JobCreate,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ApiResponse[JobOut]:
    """Enqueue a persistent background job.

    Enforces independent per-channel rate limiting (`rest_api`, `email`, `sms`,
    or `webhook`) so one channel's traffic never consumes another channel's quota.
    """
    subject = f"{current_user.id}:{request.client.host if request.client else 'unknown'}"
    rl_result = rate_limiter.enforce(channel=payload.channel, subject=subject, db=db)
    for header, value in rl_result.to_headers().items():
        response.headers[header] = value

    job = job_service.create_job(db, payload, actor=current_user)
    return ApiResponse(data=JobOut.model_validate(job), message="Job enqueued successfully.")


@router.get(
    "",
    response_model=PaginatedResponse[JobOut],
    summary="List background jobs with pagination, status/channel filters, and sorting",
    responses={401: {"model": ErrorResponse}},
)
def list_jobs(
    page: int | None = Query(default=None, ge=1),
    limit: int | None = Query(default=None, ge=1),
    offset: int | None = Query(default=None, ge=0),
    status_filter: str | None = Query(default=None, alias="status"),
    channel: str | None = Query(default=None, description="rest_api/email/sms/webhook"),
    search: str | None = Query(default=None, description="Search by job ID, type, or error"),
    sort_by: str = Query(default="created_at"),
    sort_order: str = Query(default="desc"),
    db: Session = Depends(get_db),
    _current_user: User = Depends(get_current_user),
) -> PaginatedResponse[JobOut]:
    resolved_page, resolved_limit, resolved_offset = resolve_pagination(page=page, limit=limit, offset=offset)
    items, total = job_service.list_jobs(
        db,
        limit=resolved_limit,
        offset=resolved_offset,
        status=status_filter,
        channel=channel,
        search=search,
        sort_by=sort_by,
        sort_order=sort_order,
    )
    return PaginatedResponse(
        data=[JobOut.model_validate(item) for item in items],
        pagination=build_pagination_meta(page=resolved_page, limit=resolved_limit, total=total),
    )


@router.get(
    "/{job_id}",
    response_model=ApiResponse[JobOut],
    summary="Get full background job details including retry history",
    responses={401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
def get_job(
    job_id: str,
    db: Session = Depends(get_db),
    _current_user: User = Depends(get_current_user),
) -> ApiResponse[JobOut]:
    job = job_service.get_job(db, job_id)
    return ApiResponse(data=JobOut.model_validate(job))


@router.get(
    "/{job_id}/status",
    response_model=JobStatusOut,
    summary="Get lightweight job status and retry telemetry",
    responses={401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
def get_job_status(
    job_id: str,
    db: Session = Depends(get_db),
    _current_user: User = Depends(get_current_user),
) -> JobStatusOut:
    """Return focused job status metadata for polling and monitoring."""
    job = job_service.get_job(db, job_id)
    return JobStatusOut(
        job_id=job.id,
        status=job.status,
        channel=job.channel,
        job_type=job.job_type,
        retry_count=job.retry_count,
        max_retries=job.max_retries,
        created_at=job.created_at,
        updated_at=job.updated_at,
        started_at=job.started_at,
        completed_at=job.completed_at,
        failed_at=job.failed_at,
        next_retry_at=job.next_retry_at,
        last_error=job.last_error,
    )
