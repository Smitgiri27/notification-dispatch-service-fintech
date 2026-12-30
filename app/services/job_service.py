"""Job creation, status tracking, pagination, exponential backoff, and Dead Letter Queue logic."""

from __future__ import annotations

from datetime import timedelta
import logging
from typing import Any

from sqlalchemy import asc, desc, func, or_, select, update
from sqlalchemy.orm import Session

from app.config import VALID_CHANNELS, get_settings
from app.models.dead_letter_job import DeadLetterJob
from app.models.dead_letter_notification import DeadLetterNotification
from app.models.job import Job
from app.models.notification import Notification
from app.models.user import User
from app.providers.base import PermanentProviderError
from app.schemas.job import JobCreate
from app.services.audit_service import record_audit_log
from app.services.redis_client import redis_manager
from app.utils.exceptions import (
    ConflictAppError,
    InvalidStateAppError,
    NotFoundAppError,
    ValidationAppError,
)
from app.utils.time_utils import to_iso_utc, utc_now
from app.workers.backoff import calculate_backoff_delay
from app.workers.handlers import JOB_HANDLERS, execute_job_handler

logger = logging.getLogger(__name__)

_ALLOWED_JOB_SORT = {
    "created_at": Job.created_at,
    "updated_at": Job.updated_at,
    "status": Job.status,
    "channel": Job.channel,
    "retry_count": Job.retry_count,
}


def create_job(db: Session, payload: JobCreate, actor: User | None = None) -> Job:
    """Persist a new background job and notify Redis queue if available."""
    settings = get_settings()

    if payload.job_type not in JOB_HANDLERS:
        supported = ", ".join(sorted(JOB_HANDLERS))
        raise ValidationAppError(
            f"Unsupported job_type '{payload.job_type}'. Supported types: {supported}."
        )

    if payload.idempotency_key:
        existing = db.execute(
            select(Job).where(Job.idempotency_key == payload.idempotency_key)
        ).scalar_one_or_none()
        if existing is not None:
            raise ConflictAppError(
                f"Job with idempotency_key '{payload.idempotency_key}' already exists.",
                code="DUPLICATE_JOB",
            )

    now = utc_now()
    job = Job(
        job_type=payload.job_type,
        channel=payload.channel,
        status="pending",
        payload=payload.payload,
        result=None,
        retry_count=0,
        max_retries=settings.job_max_retries if payload.max_retries is None else payload.max_retries,
        retry_history=[],
        last_error=None,
        next_retry_at=now,
        created_by=actor.id if actor is not None else None,
        idempotency_key=payload.idempotency_key,
        created_at=now,
        updated_at=now,
    )
    db.add(job)
    db.flush()

    record_audit_log(
        db,
        entity_type="job",
        entity_id=job.id,
        action="JOB_CREATED",
        actor=actor,
        details={
            "job_type": job.job_type,
            "channel": job.channel,
            "max_retries": job.max_retries,
        },
    )
    db.commit()
    db.refresh(job)

    redis_manager.push_job(job.id)
    return job


def get_job(db: Session, job_id: str, *, include_deleted: bool = False) -> Job:
    stmt = select(Job).where(Job.id == job_id)
    if not include_deleted:
        stmt = stmt.where(Job.is_deleted.is_(False))
    job = db.execute(stmt).scalar_one_or_none()
    if job is None:
        raise NotFoundAppError(f"Job '{job_id}' not found.", code="JOB_NOT_FOUND")
    return job


def list_jobs(
    db: Session,
    *,
    limit: int,
    offset: int,
    status: str | None = None,
    channel: str | None = None,
    search: str | None = None,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    include_deleted: bool = False,
) -> tuple[list[Job], int]:
    if sort_by not in _ALLOWED_JOB_SORT:
        allowed = ", ".join(sorted(_ALLOWED_JOB_SORT))
        raise ValidationAppError(f"Invalid sort_by '{sort_by}'. Allowed: {allowed}.")
    if sort_order not in ("asc", "desc"):
        raise ValidationAppError("sort_order must be 'asc' or 'desc'.")

    filters = []
    if not include_deleted:
        filters.append(Job.is_deleted.is_(False))
    if status:
        if status not in ("pending", "processing", "completed", "failed", "dead_letter"):
            raise ValidationAppError(f"Invalid job status '{status}'.")
        filters.append(Job.status == status)
    if channel:
        if channel not in VALID_CHANNELS:
            raise ValidationAppError(f"Invalid job channel '{channel}'.")
        filters.append(Job.channel == channel)
    if search:
        pattern = f"%{search.strip()}%"
        filters.append(or_(Job.id.ilike(pattern), Job.job_type.ilike(pattern), Job.last_error.ilike(pattern)))

    total = int(db.execute(select(func.count(Job.id)).where(*filters)).scalar_one())
    order_col = _ALLOWED_JOB_SORT[sort_by]
    order_expr = asc(order_col) if sort_order == "asc" else desc(order_col)
    items = list(
        db.execute(
            select(Job).where(*filters).order_by(order_expr, asc(Job.id)).offset(offset).limit(limit)
        )
        .scalars()
        .all()
    )
    return items, total


def claim_next_due_job(db: Session, *, preferred_job_id: str | None = None) -> Job | None:
    """Atomically claim one eligible job (pending or retry-due failed) for processing."""
    now = utc_now()

    candidate_id: str | None = None
    if preferred_job_id:
        candidate = db.execute(
            select(Job.id).where(
                Job.id == preferred_job_id,
                Job.is_deleted.is_(False),
                Job.status.in_(("pending", "failed")),
                or_(Job.next_retry_at.is_(None), Job.next_retry_at <= now),
            )
        ).scalar_one_or_none()
        candidate_id = candidate

    if candidate_id is None:
        candidate_id = db.execute(
            select(Job.id)
            .where(
                Job.is_deleted.is_(False),
                Job.status.in_(("pending", "failed")),
                or_(Job.next_retry_at.is_(None), Job.next_retry_at <= now),
            )
            .order_by(asc(Job.next_retry_at), asc(Job.created_at))
            .limit(1)
        ).scalar_one_or_none()

    if candidate_id is None:
        return None

    claimed = db.execute(
        update(Job)
        .where(
            Job.id == candidate_id,
            Job.status.in_(("pending", "failed")),
        )
        .values(status="processing", started_at=now, updated_at=now)
    )
    if claimed.rowcount != 1:
        db.rollback()
        return None

    db.commit()
    return db.get(Job, candidate_id)


def process_single_job(db: Session, job_id: str) -> Job:
    """Execute an already-claimed job, handling success, exponential backoff, and DLQ transfer."""
    settings = get_settings()
    job = db.get(Job, job_id)
    if job is None:
        raise NotFoundAppError(f"Job '{job_id}' not found.", code="JOB_NOT_FOUND")

    try:
        result = execute_job_handler(db, job)
        now = utc_now()
        job.status = "completed"
        job.result = result
        job.completed_at = now
        job.next_retry_at = None
        job.updated_at = now

        record_audit_log(
            db,
            entity_type="job",
            entity_id=job.id,
            action="JOB_COMPLETED",
            details={"job_type": job.job_type, "channel": job.channel, "retry_count": job.retry_count},
        )
        db.commit()
        db.refresh(job)
        return job

    except Exception as exc:
        db.rollback()
        job = db.get(Job, job_id)
        if job is None:
            raise
        now = utc_now()
        error_msg = str(exc) or exc.__class__.__name__
        history = list(job.retry_history or [])
        current_retries = int(job.retry_count)
        next_retry_count = current_retries + 1
        is_permanent = isinstance(exc, PermanentProviderError)

        linked_notification: Notification | None = None
        notif_id = (job.payload or {}).get("notification_id")
        if notif_id is not None:
            try:
                linked_notification = db.get(Notification, int(notif_id))
            except (TypeError, ValueError):
                linked_notification = None

        if is_permanent or next_retry_count > job.max_retries:
            history.append(
                {
                    "attempt": current_retries + 1,
                    "timestamp": to_iso_utc(now),
                    "error": error_msg,
                    "delay_seconds": None,
                    "action": "moved_to_dead_letter_permanent" if is_permanent else "moved_to_dead_letter",
                }
            )
            job.status = "dead_letter"
            job.last_error = error_msg
            job.failed_at = now
            job.next_retry_at = None
            job.retry_history = history
            job.updated_at = now

            dlq_entry = DeadLetterJob(
                original_job_id=job.id,
                job_type=job.job_type,
                channel=job.channel,
                payload=job.payload,
                failure_reason=error_msg,
                retry_count=job.retry_count,
                max_retries=job.max_retries,
                retry_history=history,
                status="dead_letter",
                failed_at=now,
                created_at=now,
                updated_at=now,
            )
            db.add(dlq_entry)
            db.flush()

            if linked_notification is not None:
                linked_notification.status = "dead_letter"
                linked_notification.retry_count = job.retry_count
                linked_notification.error_message = error_msg
                linked_notification.updated_at = now
                db.add(
                    DeadLetterNotification(
                        notification_id=linked_notification.id,
                        job_id=job.id,
                        dead_letter_job_id=dlq_entry.id,
                        channel=linked_notification.channel,
                        failure_reason=error_msg,
                        retry_count=job.retry_count,
                        status="dead_letter",
                        failed_at=now,
                        created_at=now,
                        updated_at=now,
                    )
                )

            record_audit_log(
                db,
                entity_type="dead_letter_job",
                entity_id=dlq_entry.id,
                action="JOB_MOVED_TO_DLQ",
                details={
                    "original_job_id": job.id,
                    "job_type": job.job_type,
                    "channel": job.channel,
                    "retry_count": job.retry_count,
                    "max_retries": job.max_retries,
                    "failure_reason": error_msg,
                    "permanent_error": is_permanent,
                },
            )
            db.commit()
            db.refresh(job)
            logger.warning(
                "Job %s moved to dead-letter queue (dlq_id=%s, permanent=%s): %s",
                job.id,
                dlq_entry.id,
                is_permanent,
                error_msg,
            )
            return job

        # Schedule retry with exponential backoff: min(base_delay * (2 ** retry_count), maximum_delay)
        delay_seconds = calculate_backoff_delay(
            current_retries,
            base_delay=settings.job_backoff_base_delay_seconds,
            maximum_delay=settings.job_backoff_max_delay_seconds,
        )
        next_retry_at = now + timedelta(seconds=delay_seconds)
        history.append(
            {
                "attempt": current_retries + 1,
                "timestamp": to_iso_utc(now),
                "error": error_msg,
                "delay_seconds": delay_seconds,
                "next_retry_at": to_iso_utc(next_retry_at),
                "action": "scheduled_retry",
            }
        )
        job.retry_count = next_retry_count
        job.status = "failed"
        job.last_error = error_msg
        job.failed_at = now
        job.next_retry_at = next_retry_at
        job.retry_history = history
        job.updated_at = now

        if linked_notification is not None:
            linked_notification.status = "retrying"
            linked_notification.retry_count = next_retry_count
            linked_notification.error_message = error_msg
            linked_notification.updated_at = now

        record_audit_log(
            db,
            entity_type="job",
            entity_id=job.id,
            action="JOB_RETRY_SCHEDULED",
            details={
                "retry_count": next_retry_count,
                "max_retries": job.max_retries,
                "delay_seconds": delay_seconds,
                "next_retry_at": to_iso_utc(next_retry_at),
                "error": error_msg,
            },
        )
        db.commit()
        db.refresh(job)
        logger.info(
            "Job %s failed (retry %d/%d); retrying in %.2fs: %s",
            job.id,
            next_retry_count,
            job.max_retries,
            delay_seconds,
            error_msg,
        )
        return job


def process_next_job(db: Session) -> Job | None:
    """Pop/claim and process the next eligible background job (if any)."""
    preferred_id = redis_manager.pop_job()
    job = claim_next_due_job(db, preferred_job_id=preferred_id)
    if job is None:
        return None
    return process_single_job(db, job.id)


def get_dead_letter_job(db: Session, dlq_id: str, *, include_deleted: bool = False) -> DeadLetterJob:
    stmt = select(DeadLetterJob).where(DeadLetterJob.id == dlq_id)
    if not include_deleted:
        stmt = stmt.where(DeadLetterJob.is_deleted.is_(False))
    entry = db.execute(stmt).scalar_one_or_none()
    if entry is None:
        raise NotFoundAppError(f"Dead-letter job '{dlq_id}' not found.", code="DEAD_LETTER_NOT_FOUND")
    return entry


def list_dead_letter_jobs(
    db: Session,
    *,
    limit: int,
    offset: int,
    status: str | None = None,
    channel: str | None = None,
    search: str | None = None,
    sort_by: str = "created_at",
    sort_order: str = "desc",
) -> tuple[list[DeadLetterJob], int]:
    sort_map = {
        "created_at": DeadLetterJob.created_at,
        "failed_at": DeadLetterJob.failed_at,
        "status": DeadLetterJob.status,
        "channel": DeadLetterJob.channel,
    }
    if sort_by not in sort_map:
        raise ValidationAppError(f"Invalid sort_by '{sort_by}'. Allowed: {', '.join(sorted(sort_map))}.")
    if sort_order not in ("asc", "desc"):
        raise ValidationAppError("sort_order must be 'asc' or 'desc'.")

    filters = [DeadLetterJob.is_deleted.is_(False)]
    if status:
        if status not in ("dead_letter", "retried", "resolved"):
            raise ValidationAppError(f"Invalid dead-letter status '{status}'.")
        filters.append(DeadLetterJob.status == status)
    if channel:
        if channel not in VALID_CHANNELS:
            raise ValidationAppError(f"Invalid channel '{channel}'.")
        filters.append(DeadLetterJob.channel == channel)
    if search:
        pattern = f"%{search.strip()}%"
        filters.append(
            or_(
                DeadLetterJob.original_job_id.ilike(pattern),
                DeadLetterJob.job_type.ilike(pattern),
                DeadLetterJob.failure_reason.ilike(pattern),
            )
        )

    total = int(db.execute(select(func.count(DeadLetterJob.id)).where(*filters)).scalar_one())
    order_col = sort_map[sort_by]
    order_expr = asc(order_col) if sort_order == "asc" else desc(order_col)
    items = list(
        db.execute(
            select(DeadLetterJob)
            .where(*filters)
            .order_by(order_expr, asc(DeadLetterJob.id))
            .offset(offset)
            .limit(limit)
        )
        .scalars()
        .all()
    )
    return items, total


def retry_dead_letter_job(
    db: Session,
    dlq_id: str,
    actor: User | None = None,
) -> tuple[DeadLetterJob, Job]:
    """Manually re-enqueue a dead-letter job while preserving the original DLQ history."""
    dlq = get_dead_letter_job(db, dlq_id)
    if dlq.status == "retried":
        raise InvalidStateAppError(f"Dead-letter job '{dlq.id}' has already been retried.")

    now = utc_now()
    # Keep historical payload intact while avoiding stale one-shot failure metadata only when explicitly retried.
    new_job = Job(
        job_type=dlq.job_type,
        channel=dlq.channel,
        status="pending",
        payload=dict(dlq.payload or {}),
        result=None,
        retry_count=0,
        max_retries=dlq.max_retries,
        retry_history=[
            {
                "event": "manual_retry_from_dlq",
                "dead_letter_id": dlq.id,
                "original_job_id": dlq.original_job_id,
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

    dlq.status = "retried"
    dlq.retried_at = now
    dlq.retried_by = actor.id if actor else None
    dlq.retried_job_id = new_job.id
    dlq.updated_at = now

    record_audit_log(
        db,
        entity_type="dead_letter_job",
        entity_id=dlq.id,
        action="DEAD_LETTER_RETRIED",
        actor=actor,
        details={
            "original_job_id": dlq.original_job_id,
            "new_job_id": new_job.id,
            "channel": dlq.channel,
        },
    )
    db.commit()
    db.refresh(dlq)
    db.refresh(new_job)

    redis_manager.push_job(new_job.id)
    return dlq, new_job
