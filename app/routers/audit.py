"""Read-only audit log endpoints for compliance verification (admin only)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import asc, desc, func, select
from sqlalchemy.orm import Session

from app.authentication.dependencies import require_admin
from app.database import get_db
from app.models.audit_log import AuditLog
from app.models.user import User
from app.schemas.audit import AuditLogOut
from app.schemas.common import ErrorResponse, PaginatedResponse
from app.utils.exceptions import ValidationAppError
from app.utils.pagination import build_pagination_meta, resolve_pagination

router = APIRouter(prefix="/audit-logs", tags=["Audit Logs"])


@router.get(
    "",
    response_model=PaginatedResponse[AuditLogOut],
    summary="List immutable append-only audit logs (admin only)",
    responses={401: {"model": ErrorResponse}, 403: {"model": ErrorResponse}},
)
def list_audit_logs(
    page: int | None = Query(default=None, ge=1),
    limit: int | None = Query(default=None, ge=1),
    offset: int | None = Query(default=None, ge=0),
    entity_type: str | None = Query(default=None),
    entity_id: str | None = Query(default=None),
    action: str | None = Query(default=None),
    sort_order: str = Query(default="desc"),
    db: Session = Depends(get_db),
    _admin: User = Depends(require_admin),
) -> PaginatedResponse[AuditLogOut]:
    if sort_order not in ("asc", "desc"):
        raise ValidationAppError("sort_order must be 'asc' or 'desc'.")

    filters = []
    if entity_type:
        filters.append(AuditLog.entity_type == entity_type)
    if entity_id:
        filters.append(AuditLog.entity_id == entity_id)
    if action:
        filters.append(AuditLog.action == action)

    resolved_page, resolved_limit, resolved_offset = resolve_pagination(page=page, limit=limit, offset=offset)
    total = int(db.execute(select(func.count(AuditLog.id)).where(*filters)).scalar_one())
    order_expr = asc(AuditLog.id) if sort_order == "asc" else desc(AuditLog.id)
    rows = list(
        db.execute(
            select(AuditLog).where(*filters).order_by(order_expr).offset(resolved_offset).limit(resolved_limit)
        )
        .scalars()
        .all()
    )
    return PaginatedResponse(
        data=[AuditLogOut.model_validate(row) for row in rows],
        pagination=build_pagination_meta(page=resolved_page, limit=resolved_limit, total=total),
    )
