"""Notification Template Management REST API endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.authentication.dependencies import get_current_user
from app.database import get_db
from app.models.user import User
from app.schemas.common import ApiResponse, ErrorResponse, PaginatedResponse
from app.schemas.template import TemplateCreate, TemplateOut, TemplateUpdate
from app.services import template_service
from app.utils.pagination import build_pagination_meta, resolve_pagination

router = APIRouter(prefix="/templates", tags=["Notification Templates"])


@router.post(
    "",
    response_model=ApiResponse[TemplateOut],
    status_code=status.HTTP_201_CREATED,
    summary="Create a reusable notification template",
    responses={
        401: {"model": ErrorResponse},
        409: {"model": ErrorResponse, "description": "Duplicate template name for channel"},
        422: {"model": ErrorResponse},
    },
)
def create_template(
    payload: TemplateCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ApiResponse[TemplateOut]:
    template = template_service.create_template(db, payload, actor=current_user)
    return ApiResponse(
        data=TemplateOut.model_validate(template),
        message="Template created successfully.",
    )


@router.get(
    "",
    response_model=PaginatedResponse[TemplateOut],
    summary="List notification templates with pagination and filtering",
    responses={401: {"model": ErrorResponse}},
)
def list_templates(
    page: int | None = Query(default=None, ge=1),
    limit: int | None = Query(default=None, ge=1),
    offset: int | None = Query(default=None, ge=0),
    channel: str | None = Query(default=None, description="email/sms/whatsapp"),
    is_active: bool | None = Query(default=None),
    search: str | None = Query(default=None),
    sort_by: str = Query(default="created_at"),
    sort_order: str = Query(default="desc"),
    db: Session = Depends(get_db),
    _current_user: User = Depends(get_current_user),
) -> PaginatedResponse[TemplateOut]:
    resolved_page, resolved_limit, resolved_offset = resolve_pagination(
        page=page, limit=limit, offset=offset
    )
    items, total = template_service.list_templates(
        db,
        limit=resolved_limit,
        offset=resolved_offset,
        channel=channel,
        is_active=is_active,
        search=search,
        sort_by=sort_by,
        sort_order=sort_order,
    )
    return PaginatedResponse(
        data=[TemplateOut.model_validate(item) for item in items],
        pagination=build_pagination_meta(page=resolved_page, limit=resolved_limit, total=total),
    )


@router.get(
    "/{template_id}",
    response_model=ApiResponse[TemplateOut],
    summary="Get notification template details by ID",
    responses={401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
def get_template(
    template_id: int,
    db: Session = Depends(get_db),
    _current_user: User = Depends(get_current_user),
) -> ApiResponse[TemplateOut]:
    template = template_service.get_template(db, template_id)
    return ApiResponse(data=TemplateOut.model_validate(template))


@router.put(
    "/{template_id}",
    response_model=ApiResponse[TemplateOut],
    summary="Update a notification template",
    responses={
        401: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
    },
)
def update_template(
    template_id: int,
    payload: TemplateUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ApiResponse[TemplateOut]:
    template = template_service.update_template(db, template_id, payload, actor=current_user)
    return ApiResponse(
        data=TemplateOut.model_validate(template),
        message="Template updated successfully.",
    )


@router.delete(
    "/{template_id}",
    response_model=ApiResponse[TemplateOut],
    summary="Soft-delete a notification template",
    responses={401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
def delete_template(
    template_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ApiResponse[TemplateOut]:
    template = template_service.soft_delete_template(db, template_id, actor=current_user)
    return ApiResponse(
        data=TemplateOut.model_validate(template),
        message="Template soft-deleted and deactivated.",
    )
