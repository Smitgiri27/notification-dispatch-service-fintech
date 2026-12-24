"""Concrete background job handlers executed by the persistent worker."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.audit_log import AuditLog
from app.models.job import Job
from app.models.product import Product
from app.models.reservation import Reservation
from app.services.audit_service import record_audit_log
from app.services.reservation_service import expire_due_reservations
from app.utils.time_utils import to_iso_utc, utc_now

JobHandler = Callable[[Session, Job], dict[str, Any]]


def _check_simulated_failure(job: Job) -> None:
    """Allow controlled retry/backoff/DLQ testing via explicit payload directives."""
    payload = job.payload or {}
    if payload.get("force_fail") is True:
        raise RuntimeError(str(payload.get("error_message") or "Job failed due to force_fail directive."))
    fail_attempts = payload.get("fail_attempts")
    if isinstance(fail_attempts, int) and job.retry_count < fail_attempts:
        raise RuntimeError(
            f"Transient failure on attempt {job.retry_count + 1} of {fail_attempts} requested failures."
        )


def handle_email_notification(db: Session, job: Job) -> dict[str, Any]:
    _check_simulated_failure(job)
    payload = job.payload or {}
    recipient = str(payload.get("to") or "").strip()
    subject = str(payload.get("subject") or "").strip()
    if not recipient or "@" not in recipient:
        raise ValueError("email_notification requires a valid 'to' email address in payload.")
    if not subject:
        raise ValueError("email_notification requires a non-empty 'subject' in payload.")

    record_audit_log(
        db,
        entity_type="job",
        entity_id=job.id,
        action="EMAIL_DISPATCHED",
        details={"to": recipient, "subject": subject, "channel": job.channel},
    )
    return {
        "status": "dispatched",
        "channel": "email",
        "to": recipient,
        "subject": subject,
        "dispatched_at": to_iso_utc(utc_now()),
    }


def handle_sms_notification(db: Session, job: Job) -> dict[str, Any]:
    _check_simulated_failure(job)
    payload = job.payload or {}
    phone = str(payload.get("to") or payload.get("phone") or "").strip()
    message = str(payload.get("message") or "").strip()
    if not phone or len(phone) < 7:
        raise ValueError("sms_notification requires a valid 'to'/'phone' number in payload.")
    if not message:
        raise ValueError("sms_notification requires a non-empty 'message' in payload.")

    record_audit_log(
        db,
        entity_type="job",
        entity_id=job.id,
        action="SMS_DISPATCHED",
        details={"to": phone, "length": len(message), "channel": job.channel},
    )
    return {
        "status": "dispatched",
        "channel": "sms",
        "to": phone,
        "message_length": len(message),
        "dispatched_at": to_iso_utc(utc_now()),
    }


def handle_webhook_dispatch(db: Session, job: Job) -> dict[str, Any]:
    _check_simulated_failure(job)
    payload = job.payload or {}
    url = str(payload.get("url") or "").strip()
    if not url or not (url.startswith("http://") or url.startswith("https://")):
        raise ValueError("webhook_dispatch requires an http:// or https:// 'url' in payload.")

    deliver_live = bool(payload.get("live_http", False))
    body = payload.get("body", {})
    status_code: int | None = None

    if deliver_live:
        with httpx.Client(timeout=5.0) as client:
            response = client.post(url, json=body)
            status_code = response.status_code
            if response.status_code >= 400:
                raise RuntimeError(f"Webhook endpoint returned HTTP {response.status_code}")

    record_audit_log(
        db,
        entity_type="job",
        entity_id=job.id,
        action="WEBHOOK_DISPATCHED",
        details={"url": url, "live_http": deliver_live, "http_status": status_code},
    )
    return {
        "status": "dispatched",
        "channel": "webhook",
        "url": url,
        "live_http": deliver_live,
        "http_status": status_code,
        "dispatched_at": to_iso_utc(utc_now()),
    }


def handle_rest_api_sync(db: Session, job: Job) -> dict[str, Any]:
    _check_simulated_failure(job)
    payload = job.payload or {}
    active_products = int(
        db.execute(select(func.count(Product.id)).where(Product.is_deleted.is_(False))).scalar_one()
    )
    active_reservations = int(
        db.execute(
            select(func.count(Reservation.id)).where(
                Reservation.status == "active",
                Reservation.is_deleted.is_(False),
            )
        ).scalar_one()
    )
    return {
        "status": "synced",
        "sync_target": payload.get("target", "internal_inventory"),
        "active_products": active_products,
        "active_reservations": active_reservations,
        "synced_at": to_iso_utc(utc_now()),
    }


def handle_reservation_confirmation(db: Session, job: Job) -> dict[str, Any]:
    _check_simulated_failure(job)
    res_id = str((job.payload or {}).get("reservation_id") or "").strip()
    if not res_id:
        raise ValueError("reservation_confirmation requires 'reservation_id' in payload.")
    reservation = db.get(Reservation, res_id)
    if reservation is None:
        raise RuntimeError(f"Reservation '{res_id}' not found.")

    record_audit_log(
        db,
        entity_type="reservation",
        entity_id=reservation.id,
        action="RESERVATION_CONFIRMATION_SENT",
        details={"job_id": job.id, "channel": job.channel},
    )
    return {
        "status": "confirmed_notification_sent",
        "reservation_id": reservation.id,
        "product_id": reservation.product_id,
        "quantity": reservation.quantity,
        "sent_at": to_iso_utc(utc_now()),
    }


def handle_inventory_expiry_sweep(db: Session, job: Job) -> dict[str, Any]:
    _check_simulated_failure(job)
    summary = expire_due_reservations(db)
    summary["swept_at"] = to_iso_utc(utc_now())
    return summary


def handle_inventory_audit_summary(db: Session, job: Job) -> dict[str, Any]:
    _check_simulated_failure(job)
    products_total = int(db.execute(select(func.count(Product.id))).scalar_one())
    reservations_total = int(db.execute(select(func.count(Reservation.id))).scalar_one())
    audits_total = int(db.execute(select(func.count(AuditLog.id))).scalar_one())
    return {
        "products_total": products_total,
        "reservations_total": reservations_total,
        "audit_logs_total": audits_total,
        "generated_at": to_iso_utc(utc_now()),
    }


def handle_failing_demo_task(db: Session, job: Job) -> dict[str, Any]:
    """Deterministic failure handler for verifying retries, exponential backoff, and DLQ."""
    _check_simulated_failure(job)
    # If neither force_fail nor fail_attempts triggered, fail unless succeed_on_retry is met.
    payload = job.payload or {}
    if payload.get("fail_attempts") is None:
        raise RuntimeError(str(payload.get("error_message") or "Intentional failure for DLQ demonstration."))
    return {
        "status": "recovered_after_retries",
        "attempts_taken": job.retry_count + 1,
        "completed_at": to_iso_utc(utc_now()),
    }


JOB_HANDLERS: dict[str, JobHandler] = {
    "email_notification": handle_email_notification,
    "sms_notification": handle_sms_notification,
    "webhook_dispatch": handle_webhook_dispatch,
    "rest_api_sync": handle_rest_api_sync,
    "reservation_confirmation": handle_reservation_confirmation,
    "inventory_expiry_sweep": handle_inventory_expiry_sweep,
    "inventory_audit_summary": handle_inventory_audit_summary,
    "failing_demo_task": handle_failing_demo_task,
}


def execute_job_handler(db: Session, job: Job) -> dict[str, Any]:
    handler = JOB_HANDLERS.get(job.job_type)
    if handler is None:
        supported = ", ".join(sorted(JOB_HANDLERS))
        raise ValueError(f"Unsupported job_type '{job.job_type}'. Supported types: {supported}.")
    return handler(db, job)
