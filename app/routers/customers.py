"""Customer Management REST API endpoints for micro-lending shop owners."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.authentication.dependencies import get_current_user
from app.database import get_db
from app.models.user import User
from app.schemas.common import ApiResponse, ErrorResponse, PaginatedResponse
from app.schemas.customer import CustomerCreate, CustomerOut, CustomerUpdate
from app.services import customer_service
from app.utils.pagination import build_pagination_meta, resolve_pagination

router = APIRouter(prefix="/customers", tags=["Customers"])


@router.post(
    "",
    response_model=ApiResponse[CustomerOut],
    status_code=status.HTTP_201_CREATED,
    summary="Create a new micro-lending customer",
    responses={
        401: {"model": ErrorResponse},
        409: {"model": ErrorResponse, "description": "Duplicate email address"},
        422: {"model": ErrorResponse},
    },
)
def create_customer(
    payload: CustomerCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ApiResponse[CustomerOut]:
    customer = customer_service.create_customer(db, payload, actor=current_user)
    return ApiResponse(
        data=CustomerOut.model_validate(customer),
        message="Customer created successfully.",
    )


@router.get(
    "",
    response_model=PaginatedResponse[CustomerOut],
    summary="List customers with pagination, filtering, and search",
    responses={401: {"model": ErrorResponse}},
)
def list_customers(
    page: int | None = Query(default=None, ge=1),
    limit: int | None = Query(default=None, ge=1),
    offset: int | None = Query(default=None, ge=0),
    account_status: str | None = Query(default=None, description="active/inactive/suspended"),
    preferred_channel: str | None = Query(default=None, description="email/sms/whatsapp"),
    search: str | None = Query(default=None, description="Search by name, shop name, or email"),
    sort_by: str = Query(default="created_at"),
    sort_order: str = Query(default="desc"),
    include_deleted: bool = Query(default=False),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PaginatedResponse[CustomerOut]:
    resolved_page, resolved_limit, resolved_offset = resolve_pagination(
        page=page, limit=limit, offset=offset
    )
    allow_deleted = include_deleted and current_user.role == "admin"
    items, total = customer_service.list_customers(
        db,
        limit=resolved_limit,
        offset=resolved_offset,
        account_status=account_status,
        preferred_channel=preferred_channel,
        search=search,
        sort_by=sort_by,
        sort_order=sort_order,
        include_deleted=allow_deleted,
    )
    return PaginatedResponse(
        data=[CustomerOut.model_validate(item) for item in items],
        pagination=build_pagination_meta(page=resolved_page, limit=resolved_limit, total=total),
    )


@router.get(
    "/{customer_id}",
    response_model=ApiResponse[CustomerOut],
    summary="Get customer details by ID",
    responses={401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
def get_customer(
    customer_id: int,
    db: Session = Depends(get_db),
    _current_user: User = Depends(get_current_user),
) -> ApiResponse[CustomerOut]:
    customer = customer_service.get_customer(db, customer_id)
    return ApiResponse(data=CustomerOut.model_validate(customer))


@router.put(
    "/{customer_id}",
    response_model=ApiResponse[CustomerOut],
    summary="Update customer details",
    responses={
        401: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
    },
)
def update_customer(
    customer_id: int,
    payload: CustomerUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ApiResponse[CustomerOut]:
    customer = customer_service.update_customer(db, customer_id, payload, actor=current_user)
    return ApiResponse(
        data=CustomerOut.model_validate(customer),
        message="Customer updated successfully.",
    )


@router.delete(
    "/{customer_id}",
    response_model=ApiResponse[CustomerOut],
    summary="Soft-delete a customer (7-year retention)",
    responses={401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
def delete_customer(
    customer_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ApiResponse[CustomerOut]:
    customer = customer_service.soft_delete_customer(db, customer_id, actor=current_user)
    return ApiResponse(
        data=CustomerOut.model_validate(customer),
        message="Customer soft-deleted and retained under retention policy.",
    )
