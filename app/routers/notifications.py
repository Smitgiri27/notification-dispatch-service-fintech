"""Queue-backed Notification dispatch, status tracking, and DLQ REST API endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.authentication.dependencies import get_current_user, require_admin
from app.database import get_db
from app.middleware.rate_limiter import rate_limiter
from app.models.user import User
from app.schemas.common import ApiResponse, ErrorResponse, PaginatedResponse
from app.schemas.notification import (
    DeadLetterNotificationOut,
    DeadLetterNotificationRetryOut,
    NotificationCreate,
    NotificationOut,
    NotificationQueuedOut,
    NotificationStatusOut,
)
from app.services import notification_service
from app.utils.pagination import build_pagination_meta, resolve_pagination

router = APIRouter(prefix="/notifications", tags=["Notifications"])


@router.post(
    "",
    response_model=ApiResponse[NotificationQueuedOut],
    status_code=status.HTTP_202_ACCEPTED,
    summary="Queue a template-based Email, SMS, or WhatsApp notification",
    responses={
        401: {"model": ErrorResponse},
        404: {"model": ErrorResponse, "description": "Customer or template not found"},
        409: {"model": ErrorResponse, "description": "Duplicate idempotency_key or inactive entity"},
        422: {"model": ErrorResponse, "description": "Channel mismatch or missing template variables"},
        429: {"model": ErrorResponse, "description": "Independent channel rate limit exceeded"},
    },
)
def create_notification(
    payload: NotificationCreate,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ApiResponse[NotificationQueuedOut]:
    """Validate, render, persist, and enqueue a notification without blocking on delivery."""
    subject = f"{current_user.id}:{request.client.host if request.client else 'unknown'}"
    rl_result = rate_limiter.enforce(channel=payload.channel, subject=subject, db=db)
    for header, value in rl_result.to_headers().items():
        response.headers[header] = value

    notification, job = notification_service.queue_notification(db, payload, actor=current_user)
    return ApiResponse(
        data=NotificationQueuedOut(
            notification_id=notification.id,
            job_id=job.id,
            customer_id=notification.customer_id,
            template_id=notification.template_id,
            channel=notification.channel,
            status=notification.status,
            provider_mode="mock" if notification.is_simulated else "live",
            is_simulated=notification.is_simulated,
            created_at=notification.created_at,
        ),
        message=(
            "Notification queued for background processing "
            f"(provider mode: {'mock/simulated' if notification.is_simulated else 'live'})."
        ),
    )


@router.get(
    "",
    response_model=PaginatedResponse[NotificationOut],
    summary="List notifications with pagination and filtering",
    responses={401: {"model": ErrorResponse}},
)
def list_notifications(
    page: int | None = Query(default=None, ge=1),
    limit: int | None = Query(default=None, ge=1),
    offset: int | None = Query(default=None, ge=0),
    channel: str | None = Query(default=None, description="email/sms/whatsapp"),
    customer_id: int | None = Query(default=None, ge=1),
    status_filter: str | None = Query(default=None, alias="status"),
    sort_order: str = Query(default="desc"),
    db: Session = Depends(get_db),
    _current_user: User = Depends(get_current_user),
) -> PaginatedResponse[NotificationOut]:
    resolved_page, resolved_limit, resolved_offset = resolve_pagination(
        page=page, limit=limit, offset=offset
    )
    items, total = notification_service.list_notifications(
        db,
        limit=resolved_limit,
        offset=resolved_offset,
        channel=channel,
        customer_id=customer_id,
        status=status_filter,
        sort_order=sort_order,
    )
    return PaginatedResponse(
        data=[NotificationOut.model_validate(item) for item in items],
        pagination=build_pagination_meta(page=resolved_page, limit=resolved_limit, total=total),
    )


@router.get(
    "/dead-letters",
    response_model=PaginatedResponse[DeadLetterNotificationOut],
    summary="List permanently failed notifications in the DLQ (admin only)",
    responses={401: {"model": ErrorResponse}, 403: {"model": ErrorResponse}},
)
def list_dead_letter_notifications(
    page: int | None = Query(default=None, ge=1),
    limit: int | None = Query(default=None, ge=1),
    offset: int | None = Query(default=None, ge=0),
    channel: str | None = Query(default=None, description="email/sms/whatsapp"),
    status_filter: str | None = Query(default=None, alias="status"),
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> PaginatedResponse[DeadLetterNotificationOut]:
    resolved_page, resolved_limit, resolved_offset = resolve_pagination(
        page=page, limit=limit, offset=offset
    )
    items, total = notification_service.list_dead_letter_notifications(
        db,
        limit=resolved_limit,
        offset=resolved_offset,
        channel=channel,
        status=status_filter,
    )
    return PaginatedResponse(
        data=[DeadLetterNotificationOut.model_validate(item) for item in items],
        pagination=build_pagination_meta(page=resolved_page, limit=resolved_limit, total=total),
    )


@router.post(
    "/dead-letters/{dlq_id}/retry",
    response_model=ApiResponse[DeadLetterNotificationRetryOut],
    summary="Manually retry a dead-letter notification (admin only)",
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
    },
)
def retry_dead_letter_notification(
    dlq_id: int,
    db: Session = Depends(get_db),
    admin_user: User = Depends(require_admin),
) -> ApiResponse[DeadLetterNotificationRetryOut]:
    dlq, notification, new_job = notification_service.retry_dead_letter_notification(
        db, dlq_id, actor=admin_user
    )
    return ApiResponse(
        data=DeadLetterNotificationRetryOut(
            dead_letter_notification_id=dlq.id,
            notification_id=notification.id,
            new_job_id=new_job.id,
            status=dlq.status,
            retried_at=dlq.retried_at,
        ),
        message="Dead-letter notification re-enqueued for background processing.",
    )


@router.get(
    "/{notification_id}",
    response_model=ApiResponse[NotificationOut],
    summary="Get notification details by ID",
    responses={401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
def get_notification(
    notification_id: int,
    db: Session = Depends(get_db),
    _current_user: User = Depends(get_current_user),
) -> ApiResponse[NotificationOut]:
    notification = notification_service.get_notification(db, notification_id)
    return ApiResponse(data=NotificationOut.model_validate(notification))


@router.get(
    "/{notification_id}/status",
    response_model=NotificationStatusOut,
    summary="Get lightweight notification delivery status",
    responses={401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
def get_notification_status(
    notification_id: int,
    db: Session = Depends(get_db),
    _current_user: User = Depends(get_current_user),
) -> NotificationStatusOut:
    n = notification_service.get_notification(db, notification_id)
    return NotificationStatusOut(
        notification_id=n.id,
        job_id=n.job_id,
        customer_id=n.customer_id,
        template_id=n.template_id,
        channel=n.channel,
        status=n.status,
        retry_count=n.retry_count,
        max_retries=n.max_retries,
        provider_name=n.provider_name,
        provider_message_id=n.provider_message_id,
        is_simulated=n.is_simulated,
        error_message=n.error_message,
        sent_at=n.sent_at,
        created_at=n.created_at,
        updated_at=n.updated_at,
    )
