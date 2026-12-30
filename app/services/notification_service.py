"""Queue-backed notification dispatch, status tracking, and DLQ service."""

from __future__ import annotations

from sqlalchemy import asc, desc, func, select
from sqlalchemy.orm import Session

from app.config import NOTIFICATION_CHANNELS, get_settings
from app.models.customer import Customer
from app.models.dead_letter_notification import DeadLetterNotification
from app.models.job import Job
from app.models.notification import Notification
from app.models.user import User
from app.providers.factory import get_provider
from app.schemas.job import JobCreate
from app.schemas.notification import NotificationCreate
from app.services.audit_service import record_audit_log
from app.services.customer_service import get_customer
from app.services.job_service import create_job
from app.services.redis_client import redis_manager
from app.services.template_renderer import render_template_text
from app.services.template_service import get_template
from app.utils.exceptions import (
    ConflictAppError,
    InvalidStateAppError,
    NotFoundAppError,
    ValidationAppError,
)
from app.utils.masking import mask_recipient
from app.utils.time_utils import to_iso_utc, utc_now

_NOTIFICATION_JOB_TYPE_BY_CHANNEL = {
    "email": "send_email_notification",
    "sms": "send_sms_notification",
    "whatsapp": "send_whatsapp_notification",
}

_VALID_STATUSES = ("queued", "processing", "sent", "failed", "retrying", "dead_letter")


def _resolve_recipient(customer: Customer, channel: str) -> str:
    if channel == "email":
        return customer.email
    if channel == "sms":
        return customer.mobile_number
    if channel == "whatsapp":
        return customer.whatsapp_number or customer.mobile_number
    raise ValidationAppError(f"Unsupported notification channel '{channel}'.")


def queue_notification(
    db: Session,
    payload: NotificationCreate,
    actor: User | None = None,
) -> tuple[Notification, Job]:
    """Validate customer/template, render content, persist notification, and enqueue job."""
    settings = get_settings()

    if payload.idempotency_key:
        existing = db.execute(
            select(Notification).where(Notification.idempotency_key == payload.idempotency_key)
        ).scalar_one_or_none()
        if existing is not None:
            raise ConflictAppError(
                f"Notification with idempotency_key '{payload.idempotency_key}' already exists.",
                code="DUPLICATE_NOTIFICATION",
            )

    customer = get_customer(db, payload.customer_id)
    if customer.account_status != "active":
        raise InvalidStateAppError(
            f"Customer '{customer.id}' is '{customer.account_status}' and cannot receive notifications."
        )

    template = get_template(db, payload.template_id)
    if not template.is_active:
        raise InvalidStateAppError(f"Template '{template.id}' is inactive.")
    if template.channel != payload.channel:
        raise ValidationAppError(
            f"Template '{template.id}' supports channel '{template.channel}', "
            f"not '{payload.channel}'."
        )

    recipient = _resolve_recipient(customer, payload.channel)
    rendered_subject = (
        render_template_text(template.subject, payload.variables)
        if template.subject
        else None
    )
    rendered_message = render_template_text(template.body, payload.variables)

    adapter = get_provider(payload.channel)
    max_retries = settings.job_max_retries if payload.max_retries is None else payload.max_retries
    now = utc_now()

    notification = Notification(
        customer_id=customer.id,
        template_id=template.id,
        channel=payload.channel,
        recipient=recipient,
        rendered_subject=rendered_subject,
        rendered_message=rendered_message,
        variables=dict(payload.variables),
        status="queued",
        retry_count=0,
        max_retries=max_retries,
        provider_name=adapter.provider_name,
        is_simulated=adapter.is_simulated,
        idempotency_key=payload.idempotency_key,
        created_at=now,
        updated_at=now,
    )
    db.add(notification)
    db.flush()

    job_type = _NOTIFICATION_JOB_TYPE_BY_CHANNEL[payload.channel]
    job_payload = {
        "notification_id": notification.id,
        "channel": payload.channel,
    }
    job = create_job(
        db,
        JobCreate(
            job_type=job_type,
            channel=payload.channel,
            payload=job_payload,
            max_retries=max_retries,
            idempotency_key=f"notif:{payload.idempotency_key}" if payload.idempotency_key else None,
        ),
        actor=actor,
    )

    notification.job_id = job.id
    notification.updated_at = utc_now()

    record_audit_log(
        db,
        entity_type="notification",
        entity_id=str(notification.id),
        action="NOTIFICATION_QUEUED",
        actor=actor,
        details={
            "customer_id": customer.id,
            "template_id": template.id,
            "channel": payload.channel,
            "recipient_masked": mask_recipient(payload.channel, recipient),
            "job_id": job.id,
            "is_simulated": adapter.is_simulated,
        },
    )
    db.commit()
    db.refresh(notification)
    db.refresh(job)
    return notification, job


def get_notification(db: Session, notification_id: int) -> Notification:
    notification = db.get(Notification, notification_id)
    if notification is None:
        raise NotFoundAppError(
            f"Notification '{notification_id}' not found.",
            code="NOTIFICATION_NOT_FOUND",
        )
    return notification


def list_notifications(
    db: Session,
    *,
    limit: int,
    offset: int,
    channel: str | None = None,
    customer_id: int | None = None,
    status: str | None = None,
    sort_order: str = "desc",
) -> tuple[list[Notification], int]:
    if sort_order not in ("asc", "desc"):
        raise ValidationAppError("sort_order must be 'asc' or 'desc'.")

    filters = []
    if channel:
        if channel not in NOTIFICATION_CHANNELS:
            raise ValidationAppError(f"Invalid channel '{channel}'.")
        filters.append(Notification.channel == channel)
    if customer_id is not None:
        filters.append(Notification.customer_id == customer_id)
    if status:
        if status not in _VALID_STATUSES:
            raise ValidationAppError(f"Invalid notification status '{status}'.")
        filters.append(Notification.status == status)

    total = int(db.execute(select(func.count(Notification.id)).where(*filters)).scalar_one())
    order_expr = asc(Notification.created_at) if sort_order == "asc" else desc(Notification.created_at)
    items = list(
        db.execute(
            select(Notification)
            .where(*filters)
            .order_by(order_expr, asc(Notification.id))
            .offset(offset)
            .limit(limit)
        )
        .scalars()
        .all()
    )
    return items, total


def get_dead_letter_notification(db: Session, dlq_id: int) -> DeadLetterNotification:
    entry = db.get(DeadLetterNotification, dlq_id)
    if entry is None:
        raise NotFoundAppError(
            f"Dead-letter notification '{dlq_id}' not found.",
            code="DEAD_LETTER_NOTIFICATION_NOT_FOUND",
        )
    return entry


def list_dead_letter_notifications(
    db: Session,
    *,
    limit: int,
    offset: int,
    channel: str | None = None,
    status: str | None = None,
) -> tuple[list[DeadLetterNotification], int]:
    filters = []
    if channel:
        if channel not in NOTIFICATION_CHANNELS:
            raise ValidationAppError(f"Invalid channel '{channel}'.")
        filters.append(DeadLetterNotification.channel == channel)
    if status:
        if status not in ("dead_letter", "retried", "resolved"):
            raise ValidationAppError(f"Invalid dead-letter notification status '{status}'.")
        filters.append(DeadLetterNotification.status == status)

    total = int(
        db.execute(select(func.count(DeadLetterNotification.id)).where(*filters)).scalar_one()
    )
    items = list(
        db.execute(
            select(DeadLetterNotification)
            .where(*filters)
            .order_by(desc(DeadLetterNotification.created_at), desc(DeadLetterNotification.id))
            .offset(offset)
            .limit(limit)
        )
        .scalars()
        .all()
    )
    return items, total


def retry_dead_letter_notification(
    db: Session,
    dlq_id: int,
    actor: User | None = None,
) -> tuple[DeadLetterNotification, Notification, Job]:
    """Manually re-enqueue a permanently failed notification with full audit trail."""
    dlq = get_dead_letter_notification(db, dlq_id)
    if dlq.status == "retried":
        raise InvalidStateAppError(f"Dead-letter notification '{dlq.id}' has already been retried.")

    notification = get_notification(db, dlq.notification_id)
    now = utc_now()
    job_type = _NOTIFICATION_JOB_TYPE_BY_CHANNEL[notification.channel]

    new_job = Job(
        job_type=job_type,
        channel=notification.channel,
        status="pending",
        payload={"notification_id": notification.id, "channel": notification.channel},
        result=None,
        retry_count=0,
        max_retries=notification.max_retries,
        retry_history=[
            {
                "event": "manual_retry_from_notification_dlq",
                "dead_letter_notification_id": dlq.id,
                "notification_id": notification.id,
                "retried_by": actor.username if actor else "system",
                "timestamp": to_iso_utc(now),
            }
        ],
        last_error=None,
        next_retry_at=now,
        created_by=actor.id if actor else None,
        created_at=now,
        updated_at=now,
    )
    db.add(new_job)
    db.flush()

    notification.status = "queued"
    notification.job_id = new_job.id
    notification.retry_count = 0
    notification.error_message = None
    notification.updated_at = now

    dlq.status = "retried"
    dlq.retried_at = now
    dlq.retried_by = actor.id if actor else None
    dlq.retried_job_id = new_job.id
    dlq.updated_at = now

    record_audit_log(
        db,
        entity_type="dead_letter_notification",
        entity_id=str(dlq.id),
        action="DEAD_LETTER_NOTIFICATION_RETRIED",
        actor=actor,
        details={
            "notification_id": notification.id,
            "new_job_id": new_job.id,
            "channel": notification.channel,
        },
    )
    db.commit()
    db.refresh(dlq)
    db.refresh(notification)
    db.refresh(new_job)

    redis_manager.push_job(new_job.id)
    return dlq, notification, new_job
