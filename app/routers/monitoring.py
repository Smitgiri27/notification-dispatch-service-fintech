"""System health, readiness, and monitoring metrics endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.monitoring import HealthOut, MetricsOut, ReadinessOut
from app.services.monitoring_service import get_health, get_metrics, get_readiness
from app.workers.job_worker import worker_instance

router = APIRouter(tags=["System Monitoring"])


@router.get("/health", response_model=HealthOut, summary="Liveness health probe")
def health() -> HealthOut:
    """Return basic application liveness status."""
    return get_health()


@router.get("/ready", response_model=ReadinessOut, summary="Readiness probe")
def ready(response: Response, db: Session = Depends(get_db)) -> ReadinessOut:
    """Check database connectivity, Redis availability (with fallback), and worker state."""
    result = get_readiness(db, worker_running=worker_instance.is_running)
    if result.status != "ready":
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return result


@router.get("/metrics", response_model=MetricsOut, summary="Operational job and inventory metrics")
def metrics(db: Session = Depends(get_db)) -> MetricsOut:
    """Return real-time counts for jobs, channels, dead-letter queue, inventory, and retention."""
    return get_metrics(db)
