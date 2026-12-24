"""Product CRUD, pagination, soft-delete, and restore endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.authentication.dependencies import get_current_user, require_admin
from app.config import get_settings
from app.database import get_db
from app.models.user import User
from app.schemas.common import ApiResponse, ErrorResponse, PaginatedResponse
from app.schemas.product import ProductCreate, ProductOut, ProductUpdate
from app.services import product_service
from app.utils.exceptions import ForbiddenAppError
from app.utils.pagination import build_pagination_meta, resolve_pagination

router = APIRouter(prefix="/products", tags=["Products"])


@router.post(
    "",
    response_model=ApiResponse[ProductOut],
    status_code=status.HTTP_201_CREATED,
    summary="Create a new inventory product",
    responses={
        401: {"model": ErrorResponse},
        409: {"model": ErrorResponse, "description": "Duplicate SKU"},
        422: {"model": ErrorResponse},
    },
)
def create_product(
    payload: ProductCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ApiResponse[ProductOut]:
    """Create a product with initial ``available_stock == total_stock``."""
    product = product_service.create_product(db, payload, actor=current_user)
    return ApiResponse(data=ProductOut.model_validate(product), message="Product created successfully.")


@router.get(
    "",
    response_model=PaginatedResponse[ProductOut],
    summary="List products with pagination, filtering, search, and sorting",
    responses={401: {"model": ErrorResponse}, 403: {"model": ErrorResponse}},
)
def list_products(
    page: int | None = Query(default=None, ge=1, description="Page number (1-indexed)"),
    limit: int | None = Query(default=None, ge=1, description="Items per page (clamped to MAX_PAGE_SIZE)"),
    offset: int | None = Query(default=None, ge=0, description="Direct row offset (overrides page)"),
    status_filter: str | None = Query(default=None, alias="status", description="Filter by active/inactive/discontinued"),
    search: str | None = Query(default=None, description="Search by SKU, name, or description"),
    sort_by: str = Query(default="created_at", description="Sort column"),
    sort_order: str = Query(default="desc", description="asc or desc"),
    include_deleted: bool = Query(default=False, description="Include soft-deleted records (admin only)"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PaginatedResponse[ProductOut]:
    """Return a paginated list of products. Soft-deleted records are excluded by default."""
    if include_deleted and current_user.role != "admin":
        raise ForbiddenAppError("Only administrators can view soft-deleted products.")

    resolved_page, resolved_limit, resolved_offset = resolve_pagination(page=page, limit=limit, offset=offset)
    max_size = get_settings().max_page_size
    if limit is not None and limit > max_size:
        resolved_limit = max_size

    items, total = product_service.list_products(
        db,
        limit=resolved_limit,
        offset=resolved_offset,
        status=status_filter,
        search=search,
        sort_by=sort_by,
        sort_order=sort_order,
        include_deleted=include_deleted,
    )
    return PaginatedResponse(
        data=[ProductOut.model_validate(item) for item in items],
        pagination=build_pagination_meta(page=resolved_page, limit=resolved_limit, total=total),
    )


@router.get(
    "/{product_id}",
    response_model=ApiResponse[ProductOut],
    summary="Get a product by ID or SKU",
    responses={401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
def get_product(
    product_id: str,
    include_deleted: bool = Query(default=False, description="Allow fetching soft-deleted product (admin only)"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ApiResponse[ProductOut]:
    if include_deleted and current_user.role != "admin":
        raise ForbiddenAppError("Only administrators can view soft-deleted products.")
    product = product_service.get_product(db, product_id, include_deleted=include_deleted)
    return ApiResponse(data=ProductOut.model_validate(product))


@router.put(
    "/{product_id}",
    response_model=ApiResponse[ProductOut],
    summary="Update product details or adjust stock",
    responses={401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}},
)
def update_product(
    product_id: str,
    payload: ProductUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ApiResponse[ProductOut]:
    product = product_service.update_product(db, product_id, payload, actor=current_user)
    return ApiResponse(data=ProductOut.model_validate(product), message="Product updated successfully.")


@router.delete(
    "/{product_id}",
    response_model=ApiResponse[ProductOut],
    summary="Soft-delete a product (retained for 7+ years)",
    responses={401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}},
)
def delete_product(
    product_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ApiResponse[ProductOut]:
    """Soft-delete a product by setting ``deleted_at`` and a 7-year ``retention_until`` timestamp."""
    product = product_service.soft_delete_product(db, product_id, actor=current_user)
    return ApiResponse(
        data=ProductOut.model_validate(product),
        message="Product soft-deleted and retained per seven-year retention policy.",
    )


@router.post(
    "/{product_id}/restore",
    response_model=ApiResponse[ProductOut],
    summary="Restore a soft-deleted product (admin only)",
    responses={401: {"model": ErrorResponse}, 403: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
def restore_product(
    product_id: str,
    db: Session = Depends(get_db),
    admin_user: User = Depends(require_admin),
) -> ApiResponse[ProductOut]:
    """Restore a previously soft-deleted product and log the restoration event."""
    product = product_service.restore_product(db, product_id, actor=admin_user)
    return ApiResponse(data=ProductOut.model_validate(product), message="Product restored successfully.")
