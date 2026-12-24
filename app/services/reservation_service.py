"""Transaction-safe reservation management with concurrency guards and 7-year retention."""

from __future__ import annotations

from datetime import timedelta
import logging
import random
import time

from sqlalchemy import asc, desc, func, or_, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import is_postgres
from app.models.product import Product
from app.models.reservation import Reservation
from app.models.user import User
from app.schemas.reservation import ReservationCreate, ReservationUpdate
from app.services.audit_service import record_audit_log
from app.utils.exceptions import (
    DatabaseAppError,
    InsufficientStockAppError,
    InvalidStateAppError,
    NotFoundAppError,
    ValidationAppError,
)
from app.utils.time_utils import calculate_retention_until, ensure_utc, utc_now

logger = logging.getLogger(__name__)

_ALLOWED_SORT_COLUMNS = {
    "created_at": Reservation.created_at,
    "updated_at": Reservation.updated_at,
    "expires_at": Reservation.expires_at,
    "quantity": Reservation.quantity,
    "status": Reservation.status,
}


def _is_sqlite_busy(exc: OperationalError) -> bool:
    msg = str(exc).lower()
    return "locked" in msg or "busy" in msg


def _run_with_busy_retry(db: Session, fn, max_retries: int = 12):
    """Retry transient SQLite write-lock contention safely with rollback + jittered backoff."""
    attempt = 0
    while True:
        try:
            return fn()
        except OperationalError as exc:
            db.rollback()
            if not _is_sqlite_busy(exc) or attempt >= max_retries:
                raise
            attempt += 1
            delay = min(0.015 * (2 ** min(attempt, 5)), 0.25) + random.uniform(0.0, 0.025)
            time.sleep(delay)


def _find_product_for_update(db: Session, product_ref: str) -> Product:
    stmt = select(Product).where(or_(Product.id == product_ref, Product.sku == product_ref))
    if is_postgres(db):
        stmt = stmt.with_for_update()
    product = db.execute(stmt).scalar_one_or_none()
    if product is None:
        raise NotFoundAppError(f"Product '{product_ref}' not found.", code="PRODUCT_NOT_FOUND")
    return product


def _find_reservation(db: Session, reservation_id: str, *, include_deleted: bool = False) -> Reservation:
    stmt = select(Reservation).where(Reservation.id == reservation_id)
    if not include_deleted:
        stmt = stmt.where(Reservation.is_deleted.is_(False))
    res = db.execute(stmt).scalar_one_or_none()
    if res is None:
        raise NotFoundAppError(f"Reservation '{reservation_id}' not found.", code="RESERVATION_NOT_FOUND")
    return res


def create_reservation(
    db: Session,
    payload: ReservationCreate,
    actor: User | None = None,
) -> Reservation:
    """Atomically reserve product inventory using guarded conditional UPDATE."""
    settings = get_settings()
    ttl = payload.expiry_seconds or settings.default_reservation_expiry_seconds

    def _op() -> Reservation:
        product = _find_product_for_update(db, payload.product_id)
        if product.is_deleted:
            raise InvalidStateAppError(f"Product '{product.sku}' is soft-deleted and cannot be reserved.")
        if product.status != "active":
            raise InvalidStateAppError(
                f"Product '{product.sku}' has status '{product.status}' and cannot be reserved."
            )

        now = utc_now()
        expires_at = now + timedelta(seconds=ttl)

        # Atomic conditional decrement prevents negative stock & overselling under concurrency.
        upd = db.execute(
            update(Product)
            .where(
                Product.id == product.id,
                Product.is_deleted.is_(False),
                Product.available_stock >= payload.quantity,
            )
            .values(
                available_stock=Product.available_stock - payload.quantity,
                updated_at=now,
            )
        )
        if upd.rowcount != 1:
            db.rollback()
            raise InsufficientStockAppError(
                f"Insufficient stock for product '{product.sku}': "
                f"requested={payload.quantity}, available={product.available_stock}."
            )

        reservation = Reservation(
            product_id=product.id,
            user_id=actor.id if actor is not None else None,
            quantity=payload.quantity,
            status="active",
            notes=payload.notes,
            expires_at=expires_at,
            created_at=now,
            updated_at=now,
        )
        db.add(reservation)
        db.flush()

        record_audit_log(
            db,
            entity_type="reservation",
            entity_id=reservation.id,
            action="RESERVATION_CREATED",
            actor=actor,
            details={
                "product_id": product.id,
                "sku": product.sku,
                "quantity": payload.quantity,
                "expiry_seconds": ttl,
                "expires_at": expires_at.isoformat(),
            },
        )
        db.commit()
        db.refresh(reservation)
        return reservation

    return _run_with_busy_retry(db, _op)


def get_reservation(db: Session, reservation_id: str, *, include_deleted: bool = False) -> Reservation:
    return _find_reservation(db, reservation_id, include_deleted=include_deleted)


def list_reservations(
    db: Session,
    *,
    limit: int,
    offset: int,
    product_id: str | None = None,
    status: str | None = None,
    search: str | None = None,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    include_deleted: bool = False,
) -> tuple[list[Reservation], int]:
    if sort_by not in _ALLOWED_SORT_COLUMNS:
        allowed = ", ".join(sorted(_ALLOWED_SORT_COLUMNS))
        raise ValidationAppError(f"Invalid sort_by '{sort_by}'. Allowed: {allowed}.")
    if sort_order not in ("asc", "desc"):
        raise ValidationAppError("sort_order must be 'asc' or 'desc'.")

    filters = []
    if not include_deleted:
        filters.append(Reservation.is_deleted.is_(False))
    if product_id:
        prod = db.execute(
            select(Product.id).where(or_(Product.id == product_id, Product.sku == product_id))
        ).scalar_one_or_none()
        filters.append(Reservation.product_id == (prod if prod else product_id))
    if status:
        if status not in ("active", "confirmed", "expired", "cancelled"):
            raise ValidationAppError(
                f"Invalid reservation status '{status}'. Allowed: active, confirmed, expired, cancelled."
            )
        filters.append(Reservation.status == status)
    if search:
        pattern = f"%{search.strip()}%"
        filters.append(
            or_(
                Reservation.id.ilike(pattern),
                Reservation.product_id.ilike(pattern),
                Reservation.notes.ilike(pattern),
            )
        )

    total = int(db.execute(select(func.count(Reservation.id)).where(*filters)).scalar_one())
    order_col = _ALLOWED_SORT_COLUMNS[sort_by]
    order_expr = asc(order_col) if sort_order == "asc" else desc(order_col)
    items = list(
        db.execute(
            select(Reservation)
            .where(*filters)
            .order_by(order_expr, asc(Reservation.id))
            .offset(offset)
            .limit(limit)
        )
        .scalars()
        .all()
    )
    return items, total


def update_reservation(
    db: Session,
    reservation_id: str,
    payload: ReservationUpdate,
    actor: User | None = None,
) -> Reservation:
    """Safely update reservation notes, expiry, quantity, or status (confirmed/cancelled)."""

    def _op() -> Reservation:
        reservation = _find_reservation(db, reservation_id, include_deleted=False)
        product = _find_product_for_update(db, reservation.product_id)
        now = utc_now()
        changes: dict[str, object] = {}

        if payload.notes is not None and payload.notes != reservation.notes:
            changes["notes"] = {"before": reservation.notes, "after": payload.notes}
            reservation.notes = payload.notes

        if payload.expiry_seconds is not None:
            if reservation.status != "active":
                raise InvalidStateAppError("Only active reservations can update expiry_seconds.")
            new_exp = now + timedelta(seconds=payload.expiry_seconds)
            changes["expires_at"] = {"before": reservation.expires_at.isoformat(), "after": new_exp.isoformat()}
            reservation.expires_at = new_exp

        if payload.quantity is not None and payload.quantity != reservation.quantity:
            if reservation.status != "active":
                raise InvalidStateAppError("Only active reservations can change quantity.")
            delta = payload.quantity - reservation.quantity
            if delta > 0:
                upd = db.execute(
                    update(Product)
                    .where(
                        Product.id == product.id,
                        Product.is_deleted.is_(False),
                        Product.available_stock >= delta,
                    )
                    .values(available_stock=Product.available_stock - delta, updated_at=now)
                )
                if upd.rowcount != 1:
                    db.rollback()
                    raise InsufficientStockAppError(
                        f"Insufficient stock to increase reservation by {delta} units."
                    )
            else:
                release = -delta
                upd = db.execute(
                    update(Product)
                    .where(
                        Product.id == product.id,
                        Product.available_stock + release <= Product.total_stock,
                    )
                    .values(available_stock=Product.available_stock + release, updated_at=now)
                )
                if upd.rowcount != 1:
                    db.rollback()
                    raise DatabaseAppError("Stock consistency guard failed while reducing reservation.")
            changes["quantity"] = {"before": reservation.quantity, "after": payload.quantity}
            reservation.quantity = payload.quantity

        if payload.status is not None and payload.status != reservation.status:
            if reservation.status != "active":
                raise InvalidStateAppError(
                    f"Cannot transition reservation from '{reservation.status}' to '{payload.status}'."
                )
            if payload.status == "cancelled":
                transition = db.execute(
                    update(Reservation)
                    .where(
                        Reservation.id == reservation.id,
                        Reservation.status == "active",
                        Reservation.is_deleted.is_(False),
                    )
                    .values(status="cancelled", cancelled_at=now, updated_at=now)
                )
                if transition.rowcount != 1:
                    db.rollback()
                    raise InvalidStateAppError("Reservation was modified concurrently and cannot be cancelled.")
                db.execute(
                    update(Product)
                    .where(
                        Product.id == product.id,
                        Product.available_stock + reservation.quantity <= Product.total_stock,
                    )
                    .values(available_stock=Product.available_stock + reservation.quantity, updated_at=now)
                )
            elif payload.status == "confirmed":
                if ensure_utc(reservation.expires_at) <= now:
                    raise InvalidStateAppError("Cannot confirm an expired reservation.")
                transition = db.execute(
                    update(Reservation)
                    .where(
                        Reservation.id == reservation.id,
                        Reservation.status == "active",
                        Reservation.is_deleted.is_(False),
                    )
                    .values(status="confirmed", confirmed_at=now, updated_at=now)
                )
                if transition.rowcount != 1:
                    db.rollback()
                    raise InvalidStateAppError("Reservation was modified concurrently and cannot be confirmed.")
            else:
                raise InvalidStateAppError(
                    f"Unsupported direct status transition to '{payload.status}'."
                )
            changes["status"] = {"before": "active", "after": payload.status}

        reservation.updated_at = now
        record_audit_log(
            db,
            entity_type="reservation",
            entity_id=reservation.id,
            action="RESERVATION_UPDATED",
            actor=actor,
            details=changes,
        )
        db.commit()
        db.refresh(reservation)
        return reservation

    return _run_with_busy_retry(db, _op)


def soft_delete_reservation(
    db: Session,
    reservation_id: str,
    actor: User | None = None,
) -> Reservation:
    """Soft-delete a reservation; releases held stock exactly once if it was active."""
    settings = get_settings()

    def _op() -> Reservation:
        reservation = _find_reservation(db, reservation_id, include_deleted=True)
        if reservation.is_deleted:
            raise InvalidStateAppError(f"Reservation '{reservation.id}' is already soft-deleted.")

        now = utc_now()
        retention_until = calculate_retention_until(now, years=settings.retention_years)
        previous_status = reservation.status
        released_units = 0

        if previous_status == "active":
            transition = db.execute(
                update(Reservation)
                .where(
                    Reservation.id == reservation.id,
                    Reservation.status == "active",
                    Reservation.is_deleted.is_(False),
                )
                .values(
                    status="cancelled",
                    cancelled_at=now,
                    is_deleted=True,
                    deleted_at=now,
                    retention_until=retention_until,
                    updated_at=now,
                )
            )
            if transition.rowcount != 1:
                db.rollback()
                raise InvalidStateAppError("Reservation state changed concurrently; retry soft delete.")
            db.execute(
                update(Product)
                .where(
                    Product.id == reservation.product_id,
                    Product.available_stock + reservation.quantity <= Product.total_stock,
                )
                .values(available_stock=Product.available_stock + reservation.quantity, updated_at=now)
            )
            released_units = reservation.quantity
        else:
            db.execute(
                update(Reservation)
                .where(Reservation.id == reservation.id, Reservation.is_deleted.is_(False))
                .values(
                    is_deleted=True,
                    deleted_at=now,
                    retention_until=retention_until,
                    updated_at=now,
                )
            )

        record_audit_log(
            db,
            entity_type="reservation",
            entity_id=reservation.id,
            action="RESERVATION_SOFT_DELETED",
            actor=actor,
            details={
                "product_id": reservation.product_id,
                "previous_status": previous_status,
                "released_units": released_units,
                "retention_years": settings.retention_years,
                "retention_until": retention_until.isoformat(),
            },
        )
        db.commit()
        db.refresh(reservation)
        return reservation

    return _run_with_busy_retry(db, _op)


def restore_reservation(
    db: Session,
    reservation_id: str,
    *,
    reactivate: bool = False,
    actor: User | None = None,
) -> Reservation:
    """Restore a soft-deleted reservation without double-allocating inventory."""

    def _op() -> Reservation:
        reservation = _find_reservation(db, reservation_id, include_deleted=True)
        if not reservation.is_deleted:
            raise InvalidStateAppError(f"Reservation '{reservation.id}' is not soft-deleted.")

        product = _find_product_for_update(db, reservation.product_id)
        if product.is_deleted:
            raise InvalidStateAppError(
                f"Cannot restore reservation '{reservation.id}': parent product '{product.sku}' is soft-deleted."
            )

        now = utc_now()
        previous_status = reservation.status
        previous_deleted_at = reservation.deleted_at.isoformat() if reservation.deleted_at else None
        previous_retention = reservation.retention_until.isoformat() if reservation.retention_until else None
        new_status = previous_status
        new_cancelled_at = reservation.cancelled_at

        if reactivate:
            if previous_status != "cancelled":
                raise InvalidStateAppError(
                    f"Cannot reactivate reservation with status '{previous_status}'."
                )
            if ensure_utc(reservation.expires_at) <= now:
                raise InvalidStateAppError("Cannot reactivate an expired reservation.")
            upd = db.execute(
                update(Product)
                .where(
                    Product.id == product.id,
                    Product.is_deleted.is_(False),
                    Product.available_stock >= reservation.quantity,
                )
                .values(available_stock=Product.available_stock - reservation.quantity, updated_at=now)
            )
            if upd.rowcount != 1:
                db.rollback()
                raise InsufficientStockAppError(
                    f"Insufficient stock to reactivate reservation '{reservation.id}'."
                )
            new_status = "active"
            new_cancelled_at = None

        reservation.status = new_status
        reservation.cancelled_at = new_cancelled_at
        reservation.is_deleted = False
        reservation.deleted_at = None
        reservation.retention_until = None
        reservation.updated_at = now

        record_audit_log(
            db,
            entity_type="reservation",
            entity_id=reservation.id,
            action="RESERVATION_RESTORED",
            actor=actor,
            details={
                "reactivated": reactivate,
                "previous_status": previous_status,
                "new_status": new_status,
                "previous_deleted_at": previous_deleted_at,
                "previous_retention_until": previous_retention,
            },
        )
        db.commit()
        db.refresh(reservation)
        return reservation

    return _run_with_busy_retry(db, _op)


def expire_due_reservations(db: Session) -> dict[str, int]:
    """Expire all overdue active reservations atomically, releasing stock exactly once."""
    now = utc_now()
    due_ids = list(
        db.execute(
            select(Reservation.id)
            .where(
                Reservation.status == "active",
                Reservation.expires_at <= now,
            )
            .order_by(asc(Reservation.expires_at))
        )
        .scalars()
        .all()
    )

    expired = 0
    released_units = 0
    for rid in due_ids:
        try:
            transition = db.execute(
                update(Reservation)
                .where(
                    Reservation.id == rid,
                    Reservation.status == "active",
                    Reservation.expires_at <= now,
                )
                .values(status="expired", expired_at=now, updated_at=now)
            )
            if transition.rowcount != 1:
                db.rollback()
                continue

            res = db.get(Reservation, rid)
            if res is None:
                db.rollback()
                continue

            db.execute(
                update(Product)
                .where(
                    Product.id == res.product_id,
                    Product.available_stock + res.quantity <= Product.total_stock,
                )
                .values(available_stock=Product.available_stock + res.quantity, updated_at=now)
            )
            record_audit_log(
                db,
                entity_type="reservation",
                entity_id=res.id,
                action="RESERVATION_EXPIRED",
                actor=None,
                details={
                    "product_id": res.product_id,
                    "released_units": res.quantity,
                    "expires_at": res.expires_at.isoformat(),
                },
            )
            db.commit()
            expired += 1
            released_units += int(res.quantity)
        except Exception as exc:
            db.rollback()
            logger.exception("Failed expiring reservation=%s: %s", rid, exc)

    return {"checked": len(due_ids), "expired": expired, "released_units": released_units}
