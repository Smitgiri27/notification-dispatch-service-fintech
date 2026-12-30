"""Customer management service with validation, pagination, filtering, and soft deletion."""

from __future__ import annotations

from sqlalchemy import asc, desc, func, or_, select
from sqlalchemy.orm import Session

from app.config import NOTIFICATION_CHANNELS, get_settings
from app.models.customer import Customer
from app.models.user import User
from app.schemas.customer import CustomerCreate, CustomerUpdate
from app.services.audit_service import record_audit_log
from app.utils.exceptions import ConflictAppError, NotFoundAppError, ValidationAppError
from app.utils.masking import mask_email, mask_phone
from app.utils.time_utils import calculate_retention_until, utc_now

_ALLOWED_SORT_FIELDS = {
    "id": Customer.id,
    "full_name": Customer.full_name,
    "shop_name": Customer.shop_name,
    "account_status": Customer.account_status,
    "created_at": Customer.created_at,
    "updated_at": Customer.updated_at,
}


def create_customer(db: Session, payload: CustomerCreate, actor: User | None = None) -> Customer:
    email_normalized = payload.email.lower().strip()
    existing = db.execute(select(Customer).where(Customer.email == email_normalized)).scalar_one_or_none()
    if existing is not None:
        raise ConflictAppError(
            "A customer with this email address already exists.",
            code="DUPLICATE_CUSTOMER",
        )

    now = utc_now()
    customer = Customer(
        full_name=payload.full_name,
        shop_name=payload.shop_name,
        email=email_normalized,
        mobile_number=payload.mobile_number,
        whatsapp_number=payload.whatsapp_number,
        preferred_channel=payload.preferred_channel,
        account_status=payload.account_status,
        created_at=now,
        updated_at=now,
    )
    db.add(customer)
    db.flush()

    record_audit_log(
        db,
        entity_type="customer",
        entity_id=str(customer.id),
        action="CUSTOMER_CREATED",
        actor=actor,
        details={
            "shop_name": customer.shop_name,
            "email_masked": mask_email(customer.email),
            "mobile_masked": mask_phone(customer.mobile_number),
            "preferred_channel": customer.preferred_channel,
        },
    )
    db.commit()
    db.refresh(customer)
    return customer


def get_customer(db: Session, customer_id: int, *, include_deleted: bool = False) -> Customer:
    stmt = select(Customer).where(Customer.id == customer_id)
    if not include_deleted:
        stmt = stmt.where(Customer.is_deleted.is_(False))
    customer = db.execute(stmt).scalar_one_or_none()
    if customer is None:
        raise NotFoundAppError(f"Customer '{customer_id}' not found.", code="CUSTOMER_NOT_FOUND")
    return customer


def list_customers(
    db: Session,
    *,
    limit: int,
    offset: int,
    account_status: str | None = None,
    preferred_channel: str | None = None,
    search: str | None = None,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    include_deleted: bool = False,
) -> tuple[list[Customer], int]:
    if sort_by not in _ALLOWED_SORT_FIELDS:
        raise ValidationAppError(
            f"Invalid sort_by '{sort_by}'. Allowed: {', '.join(sorted(_ALLOWED_SORT_FIELDS))}."
        )
    if sort_order not in ("asc", "desc"):
        raise ValidationAppError("sort_order must be 'asc' or 'desc'.")

    filters = []
    if not include_deleted:
        filters.append(Customer.is_deleted.is_(False))
    if account_status:
        if account_status not in ("active", "inactive", "suspended"):
            raise ValidationAppError(f"Invalid account_status '{account_status}'.")
        filters.append(Customer.account_status == account_status)
    if preferred_channel:
        if preferred_channel not in NOTIFICATION_CHANNELS:
            raise ValidationAppError(f"Invalid preferred_channel '{preferred_channel}'.")
        filters.append(Customer.preferred_channel == preferred_channel)
    if search:
        pattern = f"%{search.strip()}%"
        filters.append(
            or_(
                Customer.full_name.ilike(pattern),
                Customer.shop_name.ilike(pattern),
                Customer.email.ilike(pattern),
            )
        )

    total = int(db.execute(select(func.count(Customer.id)).where(*filters)).scalar_one())
    order_col = _ALLOWED_SORT_FIELDS[sort_by]
    order_expr = asc(order_col) if sort_order == "asc" else desc(order_col)
    items = list(
        db.execute(
            select(Customer)
            .where(*filters)
            .order_by(order_expr, asc(Customer.id))
            .offset(offset)
            .limit(limit)
        )
        .scalars()
        .all()
    )
    return items, total


def update_customer(
    db: Session,
    customer_id: int,
    payload: CustomerUpdate,
    actor: User | None = None,
) -> Customer:
    customer = get_customer(db, customer_id)
    updates = payload.model_dump(exclude_unset=True)
    if "email" in updates and updates["email"] is not None:
        normalized_email = str(updates["email"]).lower().strip()
        if normalized_email != customer.email:
            dup = db.execute(
                select(Customer).where(Customer.email == normalized_email, Customer.id != customer.id)
            ).scalar_one_or_none()
            if dup is not None:
                raise ConflictAppError(
                    "Another customer already uses this email address.",
                    code="DUPLICATE_CUSTOMER",
                )
        updates["email"] = normalized_email

    for field, value in updates.items():
        setattr(customer, field, value)
    customer.updated_at = utc_now()

    record_audit_log(
        db,
        entity_type="customer",
        entity_id=str(customer.id),
        action="CUSTOMER_UPDATED",
        actor=actor,
        details={"updated_fields": sorted(updates.keys())},
    )
    db.commit()
    db.refresh(customer)
    return customer


def soft_delete_customer(db: Session, customer_id: int, actor: User | None = None) -> Customer:
    settings = get_settings()
    customer = get_customer(db, customer_id)
    now = utc_now()
    customer.is_deleted = True
    customer.account_status = "inactive"
    customer.deleted_at = now
    customer.retention_until = calculate_retention_until(now, years=settings.retention_years)
    customer.updated_at = now

    record_audit_log(
        db,
        entity_type="customer",
        entity_id=str(customer.id),
        action="CUSTOMER_SOFT_DELETED",
        actor=actor,
        details={"retention_years": settings.retention_years},
    )
    db.commit()
    db.refresh(customer)
    return customer
