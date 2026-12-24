"""Reservation REST endpoints with concurrency safety and 7-year retention."""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Query, status
from sqlalchemy.orm import Session

from app.authentication.dependencies import get_current_user, require_admin
from app.database import get_db
from app.models.user import User
from app.schemas.common import ApiResponse, ErrorResponse, PaginatedResponse
from app.schemas.reservation import (
    ReservationCreate,
    ReservationOut,
    ReservationRestoreRequest,
    ReservationUpdate,
)
from app.services import reservation_service
from app.utils.exceptions import ForbiddenAppError
from app.utils.pagination import build_pagination_meta, resolve_pagination

router = APIRouter(prefix="/reservations", tags=["Reservations"])


@router.post(
    "",
    response_model=ApiResponse[ReservationOut],
    status_code=status.HTTP_201_CREATED,
    summary="Create a transaction-safe inventory reservation",
    responses={
        401: {"model": ErrorResponse},
        404: {"model": ErrorResponse, "description": "Product not found"},
        409: {"model": ErrorResponse, "description": "Insufficient stock or invalid product state"},
    },
)
def create_reservation(
    payload: ReservationCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ApiResponse[ReservationOut]:
    """Atomically reserve inventory units with guarded stock decrement."""
    reservation = reservation_service.create_reservation(db, payload, actor=current_user)
    return ApiResponse(
        data=ReservationOut.model_validate(reservation),
        message="Reservation created successfully.",
    )


@router.get(
    "",
    response_model=PaginatedResponse[ReservationOut],
    summary="List reservations with pagination, filtering, search, and sorting",
    responses={401: {"model": ErrorResponse}, 403: {"model": ErrorResponse}},
)
def list_reservations(
    page: int | None = Query(default=None, ge=1),
    limit: int | None = Query(default=None, ge=1),
    offset: int | None = Query(default=None, ge=0),
    product_id: str | None = Query(default=None, description="Filter by product UUID or SKU"),
    status_filter: str | None = Query(default=None, alias="status", description="active/confirmed/expired/cancelled"),
    search: str | None = Query(default=None, description="Search by reservation ID, product ID, or notes"),
    sort_by: str = Query(default="created_at"),
    sort_order: str = Query(default="desc"),
    include_deleted: bool = Query(default=False, description="Include soft-deleted records (admin only)"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PaginatedResponse[ReservationOut]:
    if include_deleted and current_user.role != "admin":
        raise ForbiddenAppError("Only administrators can view soft-deleted reservations.")

    resolved_page, resolved_limit, resolved_offset = resolve_pagination(page=page, limit=limit, offset=offset)
    items, total = reservation_service.list_reservations(
        db,
        limit=resolved_limit,
        offset=resolved_offset,
        product_id=product_id,
        status=status_filter,
        search=search,
        sort_by=sort_by,
        sort_order=sort_order,
        include_deleted=include_deleted,
    )
    return PaginatedResponse(
        data=[ReservationOut.model_validate(item) for item in items],
        pagination=build_pagination_meta(page=resolved_page, limit=resolved_limit, total=total),
    )


@router.get(
    "/{reservation_id}",
    response_model=ApiResponse[ReservationOut],
    summary="Get a reservation by ID",
    responses={401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
def get_reservation(
    reservation_id: str,
    include_deleted: bool = Query(default=False),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ApiResponse[ReservationOut]:
    if include_deleted and current_user.role != "admin":
        raise ForbiddenAppError("Only administrators can view soft-deleted reservations.")
    reservation = reservation_service.get_reservation(db, reservation_id, include_deleted=include_deleted)
    return ApiResponse(data=ReservationOut.model_validate(reservation))


@router.put(
    "/{reservation_id}",
    response_model=ApiResponse[ReservationOut],
    summary="Update a reservation (quantity, expiry, notes, confirm, or cancel)",
    responses={401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}},
)
def update_reservation(
    reservation_id: str,
    payload: ReservationUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ApiResponse[ReservationOut]:
    reservation = reservation_service.update_reservation(db, reservation_id, payload, actor=current_user)
    return ApiResponse(
        data=ReservationOut.model_validate(reservation),
        message="Reservation updated successfully.",
    )


@router.delete(
    "/{reservation_id}",
    response_model=ApiResponse[ReservationOut],
    summary="Soft-delete a reservation (releases held stock if active)",
    responses={401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}},
)
def delete_reservation(
    reservation_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ApiResponse[ReservationOut]:
    reservation = reservation_service.soft_delete_reservation(db, reservation_id, actor=current_user)
    return ApiResponse(
        data=ReservationOut.model_validate(reservation),
        message="Reservation soft-deleted and retained per seven-year retention policy.",
    )


@router.post(
    "/{reservation_id}/restore",
    response_model=ApiResponse[ReservationOut],
    summary="Restore a soft-deleted reservation (admin only)",
    responses={401: {"model": ErrorResponse}, 403: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
def restore_reservation(
    reservation_id: str,
    payload: ReservationRestoreRequest | None = Body(default=None),
    db: Session = Depends(get_db),
    admin_user: User = Depends(require_admin),
) -> ApiResponse[ReservationOut]:
    reactivate = payload.reactivate if payload is not None else False
    reservation = reservation_service.restore_reservation(
        db,
        reservation_id,
        reactivate=reactivate,
        actor=admin_user,
    )
    return ApiResponse(
        data=ReservationOut.model_validate(reservation),
        message="Reservation restored successfully.",
    )
