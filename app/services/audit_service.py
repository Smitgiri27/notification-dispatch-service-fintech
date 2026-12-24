"""Append-only audit logging helper."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.models.audit_log import AuditLog
from app.models.user import User
from app.utils.time_utils import utc_now


def record_audit_log(
    db: Session,
    *,
    entity_type: str,
    entity_id: str,
    action: str,
    actor: User | None = None,
    details: dict[str, Any] | None = None,
) -> AuditLog:
    """Insert an immutable audit trail entry into the active session."""
    entry = AuditLog(
        entity_type=entity_type,
        entity_id=str(entity_id),
        action=action,
        actor_id=actor.id if actor is not None else None,
        actor_username=actor.username if actor is not None else "system",
        details=details or {},
        created_at=utc_now(),
    )
    db.add(entry)
    return entry
