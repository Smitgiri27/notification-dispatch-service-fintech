"""Dead Letter Queue (DLQ) endpoints restricted to administrators."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.authentication.dependencies import require_admin
from app.database import get_db
from app.models.user import User
from app.schemas.common import ApiResponse, ErrorResponse, PaginatedResponse
from app.schemas.dead_letter import DeadLetterJobOut, DeadLetterRetryOut
from app.services import job_service
from app.utils.pagination import build_pagination_meta, resolve_pagination

router = APIRouter(prefix="/dead-letters", tags=["Dead Letter Queue"])


@router.get(
    "",
    response_model=PaginatedResponse[DeadLetterJobOut],
    summary="List dead-letter jobs (admin only)",
    responses={401: {"model": ErrorResponse}, 403: {"model": ErrorResponse}},
)
def list_dead_letters(
    page: int | None = Query(default=None, ge=1),
    limit: int | None = Query(default=None, ge=1),
    offset: int | None = Query(default=None, ge=0),
    status_filter: str | None = Query(default=None, alias="status"),
    channel: str | None = Query(default=None),
    search: str | None = Query(default=None),
    sort_by: str = Query(default="created_at"),
    sort_order: str = Query(default="desc"),
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> PaginatedResponse[DeadLetterJobOut]:
    resolved_page, resolved_limit, resolved_offset = resolve_pagination(page=page, limit=limit, offset=offset)
    items, total = job_service.list_dead_letter_jobs(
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
        data=[DeadLetterJobOut.model_validate(item) for item in items],
        pagination=build_pagination_meta(page=resolved_page, limit=resolved_limit, total=total),
    )


@router.get(
    "/{dead_letter_id}",
    response_model=ApiResponse[DeadLetterJobOut],
    summary="Inspect a dead-letter job entry (admin only)",
    responses={401: {"model": ErrorResponse}, 403: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
def get_dead_letter(
    dead_letter_id: str,
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> ApiResponse[DeadLetterJobOut]:
    entry = job_service.get_dead_letter_job(db, dead_letter_id)
    return ApiResponse(data=DeadLetterJobOut.model_validate(entry))


@router.post(
    "/{dead_letter_id}/retry",
    response_model=ApiResponse[DeadLetterRetryOut],
    summary="Manually retry a dead-letter job (admin only)",
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse, "description": "Already retried"},
    },
)
def retry_dead_letter(
    dead_letter_id: str,
    db: Session = Depends(get_db),
    admin_user: User = Depends(require_admin),
) -> ApiResponse[DeadLetterRetryOut]:
    """Re-enqueue a failed dead-letter job while preserving the original DLQ record."""
    dlq, new_job = job_service.retry_dead_letter_job(db, dead_letter_id, actor=admin_user)
    return ApiResponse(
        data=DeadLetterRetryOut(
            dead_letter_id=dlq.id,
            original_job_id=dlq.original_job_id,
            new_job_id=new_job.id,
            status=dlq.status,
            retried_at=dlq.retried_at,
        ),
        message="Dead-letter job re-enqueued for processing.",
    )
