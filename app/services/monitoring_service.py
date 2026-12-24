"""System health, readiness, and operational metrics aggregation."""

from __future__ import annotations

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app import __version__
from app.config import VALID_CHANNELS, get_settings
from app.middleware.rate_limiter import rate_limiter
from app.models.audit_log import AuditLog
from app.models.dead_letter_job import DeadLetterJob
from app.models.job import Job
from app.models.product import Product
from app.models.reservation import Reservation
from app.schemas.monitoring import HealthOut, MetricsOut, ReadinessOut
from app.services.redis_client import redis_manager
from app.utils.time_utils import utc_now


def get_health() -> HealthOut:
    settings = get_settings()
    return HealthOut(
        status="healthy",
        app=settings.app_name,
        version=__version__,
        timestamp=utc_now(),
    )


def get_readiness(db: Session, *, worker_running: bool = False) -> ReadinessOut:
    db_status = {"status": "ok"}
    ready = True
    try:
        db.execute(text("SELECT 1"))
    except Exception as exc:
        db_status = {"status": "error", "error": str(exc)}
        ready = False

    redis_status = redis_manager.health_check()
    worker_status = {"status": "running" if worker_running else "standby"}
    return ReadinessOut(
        status="ready" if ready else "degraded",
        database=db_status,
        redis=redis_status,
        worker=worker_status,
        timestamp=utc_now(),
    )


def get_metrics(db: Session) -> MetricsOut:
    settings = get_settings()

    job_counts_rows = db.execute(
        select(Job.status, func.count(Job.id)).where(Job.is_deleted.is_(False)).group_by(Job.status)
    ).all()
    status_map = {status: int(count) for status, count in job_counts_rows}
    jobs_summary = {
        "total": sum(status_map.values()),
        "pending": status_map.get("pending", 0),
        "processing": status_map.get("processing", 0),
        "completed": status_map.get("completed", 0),
        "failed": status_map.get("failed", 0),
        "dead_letter": status_map.get("dead_letter", 0),
    }

    channel_rows = db.execute(
        select(Job.channel, func.count(Job.id)).where(Job.is_deleted.is_(False)).group_by(Job.channel)
    ).all()
    channel_map = {ch: 0 for ch in VALID_CHANNELS}
    for ch, count in channel_rows:
        channel_map[ch] = int(count)

    dlq_count = int(
        db.execute(select(func.count(DeadLetterJob.id)).where(DeadLetterJob.is_deleted.is_(False))).scalar_one()
    )

    products_active = int(
        db.execute(select(func.count(Product.id)).where(Product.is_deleted.is_(False))).scalar_one()
    )
    products_deleted = int(
        db.execute(select(func.count(Product.id)).where(Product.is_deleted.is_(True))).scalar_one()
    )

    res_rows = db.execute(
        select(Reservation.status, func.count(Reservation.id))
        .where(Reservation.is_deleted.is_(False))
        .group_by(Reservation.status)
    ).all()
    res_map = {st: int(cnt) for st, cnt in res_rows}

    audits_total = int(db.execute(select(func.count(AuditLog.id))).scalar_one())

    channel_limits = {}
    for ch in VALID_CHANNELS:
        lim, win = settings.get_channel_rate_limit(ch)
        channel_limits[ch] = {"limit": lim, "window_seconds": win}

    return MetricsOut(
        timestamp=utc_now(),
        jobs=jobs_summary,
        jobs_by_channel=channel_map,
        dead_letter_jobs=dlq_count,
        products={"active": products_active, "soft_deleted": products_deleted},
        reservations={
            "total_active_records": sum(res_map.values()),
            "active": res_map.get("active", 0),
            "confirmed": res_map.get("confirmed", 0),
            "expired": res_map.get("expired", 0),
            "cancelled": res_map.get("cancelled", 0),
        },
        audit_logs_total=audits_total,
        rate_limit_backend=rate_limiter.active_backend(),
        channel_rate_limits=channel_limits,
        retention_policy_years=settings.retention_years,
    )
