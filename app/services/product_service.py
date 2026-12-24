"""Product CRUD, pagination, filtering, soft deletion, and safe restoration."""

from __future__ import annotations

from sqlalchemy import asc, desc, func, or_, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.product import Product
from app.models.user import User
from app.schemas.product import ProductCreate, ProductUpdate
from app.services.audit_service import record_audit_log
from app.utils.exceptions import (
    ConflictAppError,
    InsufficientStockAppError,
    InvalidStateAppError,
    NotFoundAppError,
    ValidationAppError,
)
from app.utils.time_utils import calculate_retention_until, utc_now

_ALLOWED_SORT_COLUMNS = {
    "created_at": Product.created_at,
    "updated_at": Product.updated_at,
    "name": Product.name,
    "sku": Product.sku,
    "price": Product.price,
    "available_stock": Product.available_stock,
    "total_stock": Product.total_stock,
}


def _find_product(db: Session, product_id: str, *, include_deleted: bool = False) -> Product:
    stmt = select(Product).where(or_(Product.id == product_id, Product.sku == product_id))
    if not include_deleted:
        stmt = stmt.where(Product.is_deleted.is_(False))
    product = db.execute(stmt).scalar_one_or_none()
    if product is None:
        raise NotFoundAppError(f"Product '{product_id}' not found.", code="PRODUCT_NOT_FOUND")
    return product


def create_product(db: Session, payload: ProductCreate, actor: User | None = None) -> Product:
    existing = db.execute(select(Product).where(Product.sku == payload.sku)).scalar_one_or_none()
    if existing is not None:
        raise ConflictAppError(f"Product with SKU '{payload.sku}' already exists.", code="DUPLICATE_SKU")

    now = utc_now()
    product = Product(
        sku=payload.sku,
        name=payload.name,
        description=payload.description,
        price=payload.price,
        total_stock=payload.total_stock,
        available_stock=payload.total_stock,
        status=payload.status,
        created_at=now,
        updated_at=now,
    )
    db.add(product)
    db.flush()

    record_audit_log(
        db,
        entity_type="product",
        entity_id=product.id,
        action="PRODUCT_CREATED",
        actor=actor,
        details={
            "sku": product.sku,
            "name": product.name,
            "total_stock": product.total_stock,
            "available_stock": product.available_stock,
        },
    )
    db.commit()
    db.refresh(product)
    return product


def get_product(db: Session, product_id: str, *, include_deleted: bool = False) -> Product:
    return _find_product(db, product_id, include_deleted=include_deleted)


def list_products(
    db: Session,
    *,
    limit: int,
    offset: int,
    status: str | None = None,
    search: str | None = None,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    include_deleted: bool = False,
) -> tuple[list[Product], int]:
    if sort_by not in _ALLOWED_SORT_COLUMNS:
        allowed = ", ".join(sorted(_ALLOWED_SORT_COLUMNS))
        raise ValidationAppError(f"Invalid sort_by '{sort_by}'. Allowed: {allowed}.")
    if sort_order not in ("asc", "desc"):
        raise ValidationAppError("sort_order must be 'asc' or 'desc'.")

    filters = []
    if not include_deleted:
        filters.append(Product.is_deleted.is_(False))
    if status:
        if status not in ("active", "inactive", "discontinued"):
            raise ValidationAppError(
                f"Invalid product status '{status}'. Allowed: active, inactive, discontinued."
            )
        filters.append(Product.status == status)
    if search:
        pattern = f"%{search.strip()}%"
        filters.append(
            or_(
                Product.name.ilike(pattern),
                Product.sku.ilike(pattern),
                Product.description.ilike(pattern),
            )
        )

    count_stmt = select(func.count(Product.id)).where(*filters)
    total = int(db.execute(count_stmt).scalar_one())

    order_col = _ALLOWED_SORT_COLUMNS[sort_by]
    order_expr = asc(order_col) if sort_order == "asc" else desc(order_col)
    items_stmt = (
        select(Product)
        .where(*filters)
        .order_by(order_expr, asc(Product.id))
        .offset(offset)
        .limit(limit)
    )
    items = list(db.execute(items_stmt).scalars().all())
    return items, total


def update_product(
    db: Session,
    product_id: str,
    payload: ProductUpdate,
    actor: User | None = None,
) -> Product:
    product = _find_product(db, product_id, include_deleted=False)
    changes: dict[str, object] = {}

    if payload.total_stock is not None and payload.stock_delta is not None:
        raise ValidationAppError("Provide either 'total_stock' or 'stock_delta', not both.")

    if payload.name is not None and payload.name != product.name:
        changes["name"] = {"before": product.name, "after": payload.name}
        product.name = payload.name
    if payload.description is not None and payload.description != product.description:
        changes["description"] = {"before": product.description, "after": payload.description}
        product.description = payload.description
    if payload.price is not None and float(payload.price) != float(product.price):
        changes["price"] = {"before": float(product.price), "after": float(payload.price)}
        product.price = payload.price
    if payload.status is not None and payload.status != product.status:
        changes["status"] = {"before": product.status, "after": payload.status}
        product.status = payload.status

    if payload.stock_delta is not None:
        delta = payload.stock_delta
        new_total = product.total_stock + delta
        new_available = product.available_stock + delta
        if new_total < 0 or new_available < 0:
            raise InsufficientStockAppError(
                f"Stock adjustment {delta} would cause negative stock "
                f"(available={product.available_stock}, total={product.total_stock})."
            )
        changes["stock_delta"] = delta
        changes["available_stock"] = {"before": product.available_stock, "after": new_available}
        changes["total_stock"] = {"before": product.total_stock, "after": new_total}
        product.total_stock = new_total
        product.available_stock = new_available
    elif payload.total_stock is not None:
        reserved_units = product.total_stock - product.available_stock
        if payload.total_stock < reserved_units:
            raise InsufficientStockAppError(
                f"Cannot set total_stock={payload.total_stock}: "
                f"{reserved_units} unit(s) are currently reserved."
            )
        new_available = payload.total_stock - reserved_units
        changes["available_stock"] = {"before": product.available_stock, "after": new_available}
        changes["total_stock"] = {"before": product.total_stock, "after": payload.total_stock}
        product.total_stock = payload.total_stock
        product.available_stock = new_available

    product.updated_at = utc_now()
    record_audit_log(
        db,
        entity_type="product",
        entity_id=product.id,
        action="PRODUCT_UPDATED",
        actor=actor,
        details=changes,
    )
    db.commit()
    db.refresh(product)
    return product


def soft_delete_product(db: Session, product_id: str, actor: User | None = None) -> Product:
    """Soft-delete a product and set a mandatory minimum seven-year retention timestamp."""
    settings = get_settings()
    product = _find_product(db, product_id, include_deleted=True)
    if product.is_deleted:
        raise InvalidStateAppError(f"Product '{product.id}' is already soft-deleted.")

    now = utc_now()
    retention_until = calculate_retention_until(now, years=settings.retention_years)
    product.is_deleted = True
    product.deleted_at = now
    product.retention_until = retention_until
    product.updated_at = now

    record_audit_log(
        db,
        entity_type="product",
        entity_id=product.id,
        action="PRODUCT_SOFT_DELETED",
        actor=actor,
        details={
            "sku": product.sku,
            "retention_years": settings.retention_years,
            "retention_until": retention_until.isoformat(),
        },
    )
    db.commit()
    db.refresh(product)
    return product


def restore_product(db: Session, product_id: str, actor: User | None = None) -> Product:
    """Restore a soft-deleted product after verifying stock invariants."""
    product = _find_product(db, product_id, include_deleted=True)
    if not product.is_deleted:
        raise InvalidStateAppError(f"Product '{product.id}' is not soft-deleted.")
    if product.total_stock < 0 or product.available_stock < 0 or product.available_stock > product.total_stock:
        raise InvalidStateAppError(
            f"Cannot restore product '{product.id}': stock invariant violation "
            f"(available={product.available_stock}, total={product.total_stock})."
        )

    previous_deleted_at = product.deleted_at.isoformat() if product.deleted_at else None
    previous_retention = product.retention_until.isoformat() if product.retention_until else None
    now = utc_now()
    product.is_deleted = False
    product.deleted_at = None
    product.retention_until = None
    product.updated_at = now

    record_audit_log(
        db,
        entity_type="product",
        entity_id=product.id,
        action="PRODUCT_RESTORED",
        actor=actor,
        details={
            "sku": product.sku,
            "previous_deleted_at": previous_deleted_at,
            "previous_retention_until": previous_retention,
        },
    )
    db.commit()
    db.refresh(product)
    return product
