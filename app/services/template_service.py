"""Notification template service with safe syntax validation and default seed templates."""

from __future__ import annotations

from sqlalchemy import asc, desc, func, or_, select
from sqlalchemy.orm import Session

from app.config import NOTIFICATION_CHANNELS, get_settings
from app.models.notification_template import NotificationTemplate
from app.models.user import User
from app.schemas.template import TemplateCreate, TemplateUpdate
from app.services.audit_service import record_audit_log
from app.services.template_renderer import extract_template_variables
from app.utils.exceptions import ConflictAppError, NotFoundAppError, ValidationAppError
from app.utils.time_utils import calculate_retention_until, utc_now

_ALLOWED_SORT_FIELDS = {
    "id": NotificationTemplate.id,
    "name": NotificationTemplate.name,
    "channel": NotificationTemplate.channel,
    "is_active": NotificationTemplate.is_active,
    "created_at": NotificationTemplate.created_at,
    "updated_at": NotificationTemplate.updated_at,
}

# Six standard micro-lending notification scenarios across Email, SMS, and WhatsApp.
DEFAULT_TEMPLATES: list[dict[str, object]] = [
    # 1. Loan application received
    {
        "name": "loan_application_received",
        "channel": "email",
        "subject": "Loan Application Received – {{shop_name}} ({{loan_id}})",
        "body": (
            "Dear {{customer_name}}, we have received your micro-loan application "
            "(Loan ID: {{loan_id}}) of {{loan_amount}} for {{shop_name}}. "
            "Our team is reviewing it and will update you shortly."
        ),
    },
    {
        "name": "loan_application_received",
        "channel": "sms",
        "subject": None,
        "body": "Hi {{customer_name}}, loan application {{loan_id}} for {{loan_amount}} ({{shop_name}}) received.",
    },
    {
        "name": "loan_application_received",
        "channel": "whatsapp",
        "subject": None,
        "body": (
            "Hello {{customer_name}}! We received loan application {{loan_id}} "
            "for {{loan_amount}} for {{shop_name}}. We will notify you once reviewed."
        ),
    },
    # 2. Loan approved
    {
        "name": "loan_approved",
        "channel": "email",
        "subject": "Congratulations! Loan Approved for {{shop_name}}",
        "body": (
            "Dear {{customer_name}}, your loan {{loan_id}} of {{loan_amount}} for {{shop_name}} "
            "has been approved. Your first repayment due date is {{due_date}}."
        ),
    },
    {
        "name": "loan_approved",
        "channel": "sms",
        "subject": None,
        "body": "Approved! Loan {{loan_id}} of {{loan_amount}} for {{shop_name}} is approved. Due: {{due_date}}.",
    },
    {
        "name": "loan_approved",
        "channel": "whatsapp",
        "subject": None,
        "body": (
            "Good news {{customer_name}}! Your loan {{loan_id}} of {{loan_amount}} "
            "for {{shop_name}} is approved. Next due date: {{due_date}}."
        ),
    },
    # 3. Loan rejected
    {
        "name": "loan_rejected",
        "channel": "email",
        "subject": "Update on Loan Application {{loan_id}} – {{shop_name}}",
        "body": (
            "Dear {{customer_name}}, we regret to inform you that your loan application "
            "{{loan_id}} of {{loan_amount}} for {{shop_name}} could not be approved at this time."
        ),
    },
    {
        "name": "loan_rejected",
        "channel": "sms",
        "subject": None,
        "body": "Hi {{customer_name}}, loan application {{loan_id}} for {{shop_name}} was not approved.",
    },
    {
        "name": "loan_rejected",
        "channel": "whatsapp",
        "subject": None,
        "body": (
            "Hello {{customer_name}}, your loan application {{loan_id}} ({{loan_amount}}) "
            "for {{shop_name}} could not be approved right now. Please contact support for details."
        ),
    },
    # 4. Loan repayment reminder
    {
        "name": "loan_repayment_reminder",
        "channel": "email",
        "subject": "Repayment Reminder for Loan {{loan_id}} – Due {{due_date}}",
        "body": (
            "Dear {{customer_name}}, this is a friendly reminder that a payment of "
            "{{payment_amount}} for loan {{loan_id}} ({{shop_name}}) is due on {{due_date}}."
        ),
    },
    {
        "name": "loan_repayment_reminder",
        "channel": "sms",
        "subject": None,
        "body": "Reminder: {{payment_amount}} for loan {{loan_id}} ({{shop_name}}) is due on {{due_date}}.",
    },
    {
        "name": "loan_repayment_reminder",
        "channel": "whatsapp",
        "subject": None,
        "body": (
            "Hi {{customer_name}}, friendly reminder that {{payment_amount}} for "
            "{{shop_name}} (Loan {{loan_id}}) is due on {{due_date}}."
        ),
    },
    # 5. Payment successful
    {
        "name": "payment_successful",
        "channel": "email",
        "subject": "Payment Received – Loan {{loan_id}}",
        "body": (
            "Dear {{customer_name}}, thank you! We received your payment of "
            "{{payment_amount}} for loan {{loan_id}} ({{shop_name}})."
        ),
    },
    {
        "name": "payment_successful",
        "channel": "sms",
        "subject": None,
        "body": "Payment of {{payment_amount}} received for loan {{loan_id}} ({{shop_name}}). Thank you!",
    },
    {
        "name": "payment_successful",
        "channel": "whatsapp",
        "subject": None,
        "body": (
            "Thank you {{customer_name}}! Your payment of {{payment_amount}} for "
            "Loan {{loan_id}} ({{shop_name}}) was successful."
        ),
    },
    # 6. Overdue payment reminder
    {
        "name": "overdue_payment_reminder",
        "channel": "email",
        "subject": "Overdue Payment Alert – Loan {{loan_id}} ({{shop_name}})",
        "body": (
            "Dear {{customer_name}}, your payment of {{payment_amount}} for loan {{loan_id}} "
            "({{shop_name}}) was due on {{due_date}} and is now overdue. Please pay at the earliest."
        ),
    },
    {
        "name": "overdue_payment_reminder",
        "channel": "sms",
        "subject": None,
        "body": "OVERDUE: {{payment_amount}} for loan {{loan_id}} ({{shop_name}}) was due on {{due_date}}.",
    },
    {
        "name": "overdue_payment_reminder",
        "channel": "whatsapp",
        "subject": None,
        "body": (
            "Important {{customer_name}}: Payment of {{payment_amount}} for Loan {{loan_id}} "
            "({{shop_name}}) due on {{due_date}} is overdue. Please settle it soon."
        ),
    },
]


def _resolve_and_validate_variables(
    *,
    subject: str | None,
    body: str,
    declared_variables: list[str] | None,
) -> list[str]:
    extracted = extract_template_variables(subject=subject, body=body)
    if declared_variables is None:
        return extracted

    cleaned_declared: list[str] = []
    for var in declared_variables:
        name = str(var).strip()
        if not name:
            continue
        if name not in cleaned_declared:
            cleaned_declared.append(name)

    missing_from_declared = [var for var in extracted if var not in cleaned_declared]
    if missing_from_declared:
        raise ValidationAppError(
            "Template contains placeholder(s) not listed in 'variables': "
            f"{', '.join(missing_from_declared)}."
        )
    return cleaned_declared


def create_template(
    db: Session,
    payload: TemplateCreate,
    actor: User | None = None,
) -> NotificationTemplate:
    dup = db.execute(
        select(NotificationTemplate).where(
            NotificationTemplate.name == payload.name,
            NotificationTemplate.channel == payload.channel,
        )
    ).scalar_one_or_none()
    if dup is not None:
        raise ConflictAppError(
            f"Template '{payload.name}' for channel '{payload.channel}' already exists.",
            code="DUPLICATE_TEMPLATE",
        )

    variables = _resolve_and_validate_variables(
        subject=payload.subject,
        body=payload.body,
        declared_variables=payload.variables,
    )
    now = utc_now()
    template = NotificationTemplate(
        name=payload.name,
        channel=payload.channel,
        subject=payload.subject,
        body=payload.body,
        variables=variables,
        is_active=payload.is_active,
        created_at=now,
        updated_at=now,
    )
    db.add(template)
    db.flush()

    record_audit_log(
        db,
        entity_type="notification_template",
        entity_id=str(template.id),
        action="TEMPLATE_CREATED",
        actor=actor,
        details={"name": template.name, "channel": template.channel, "variables": template.variables},
    )
    db.commit()
    db.refresh(template)
    return template


def get_template(
    db: Session,
    template_id: int,
    *,
    include_deleted: bool = False,
) -> NotificationTemplate:
    stmt = select(NotificationTemplate).where(NotificationTemplate.id == template_id)
    if not include_deleted:
        stmt = stmt.where(NotificationTemplate.is_deleted.is_(False))
    template = db.execute(stmt).scalar_one_or_none()
    if template is None:
        raise NotFoundAppError(
            f"Notification template '{template_id}' not found.",
            code="TEMPLATE_NOT_FOUND",
        )
    return template


def list_templates(
    db: Session,
    *,
    limit: int,
    offset: int,
    channel: str | None = None,
    is_active: bool | None = None,
    search: str | None = None,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    include_deleted: bool = False,
) -> tuple[list[NotificationTemplate], int]:
    if sort_by not in _ALLOWED_SORT_FIELDS:
        raise ValidationAppError(
            f"Invalid sort_by '{sort_by}'. Allowed: {', '.join(sorted(_ALLOWED_SORT_FIELDS))}."
        )
    if sort_order not in ("asc", "desc"):
        raise ValidationAppError("sort_order must be 'asc' or 'desc'.")

    filters = []
    if not include_deleted:
        filters.append(NotificationTemplate.is_deleted.is_(False))
    if channel:
        if channel not in NOTIFICATION_CHANNELS:
            raise ValidationAppError(f"Invalid channel '{channel}'.")
        filters.append(NotificationTemplate.channel == channel)
    if is_active is not None:
        filters.append(NotificationTemplate.is_active.is_(is_active))
    if search:
        pattern = f"%{search.strip()}%"
        filters.append(
            or_(
                NotificationTemplate.name.ilike(pattern),
                NotificationTemplate.body.ilike(pattern),
                NotificationTemplate.subject.ilike(pattern),
            )
        )

    total = int(db.execute(select(func.count(NotificationTemplate.id)).where(*filters)).scalar_one())
    order_col = _ALLOWED_SORT_FIELDS[sort_by]
    order_expr = asc(order_col) if sort_order == "asc" else desc(order_col)
    items = list(
        db.execute(
            select(NotificationTemplate)
            .where(*filters)
            .order_by(order_expr, asc(NotificationTemplate.id))
            .offset(offset)
            .limit(limit)
        )
        .scalars()
        .all()
    )
    return items, total


def update_template(
    db: Session,
    template_id: int,
    payload: TemplateUpdate,
    actor: User | None = None,
) -> NotificationTemplate:
    template = get_template(db, template_id)
    updates = payload.model_dump(exclude_unset=True)

    new_name = updates.get("name", template.name)
    new_channel = updates.get("channel", template.channel)
    new_subject = updates.get("subject", template.subject)
    new_body = updates.get("body", template.body)
    declared_vars = updates.get("variables")

    if new_channel == "email" and (new_subject is None or not str(new_subject).strip()):
        raise ValidationAppError("Email templates must include a non-empty 'subject'.")

    if (new_name, new_channel) != (template.name, template.channel):
        dup = db.execute(
            select(NotificationTemplate).where(
                NotificationTemplate.name == new_name,
                NotificationTemplate.channel == new_channel,
                NotificationTemplate.id != template.id,
            )
        ).scalar_one_or_none()
        if dup is not None:
            raise ConflictAppError(
                f"Template '{new_name}' for channel '{new_channel}' already exists.",
                code="DUPLICATE_TEMPLATE",
            )

    variables = _resolve_and_validate_variables(
        subject=new_subject,
        body=new_body,
        declared_variables=declared_vars,
    )

    template.name = new_name
    template.channel = new_channel
    template.subject = new_subject.strip() if isinstance(new_subject, str) else new_subject
    template.body = new_body
    template.variables = variables
    if "is_active" in updates and updates["is_active"] is not None:
        template.is_active = bool(updates["is_active"])
    template.updated_at = utc_now()

    record_audit_log(
        db,
        entity_type="notification_template",
        entity_id=str(template.id),
        action="TEMPLATE_UPDATED",
        actor=actor,
        details={"updated_fields": sorted(updates.keys()), "variables": template.variables},
    )
    db.commit()
    db.refresh(template)
    return template


def soft_delete_template(
    db: Session,
    template_id: int,
    actor: User | None = None,
) -> NotificationTemplate:
    settings = get_settings()
    template = get_template(db, template_id)
    now = utc_now()
    template.is_deleted = True
    template.is_active = False
    template.deleted_at = now
    template.retention_until = calculate_retention_until(now, years=settings.retention_years)
    template.updated_at = now

    record_audit_log(
        db,
        entity_type="notification_template",
        entity_id=str(template.id),
        action="TEMPLATE_SOFT_DELETED",
        actor=actor,
        details={"name": template.name, "channel": template.channel},
    )
    db.commit()
    db.refresh(template)
    return template


def seed_default_templates(db: Session) -> int:
    """Insert missing example micro-lending templates without overwriting existing ones."""
    created = 0
    now = utc_now()
    for tpl in DEFAULT_TEMPLATES:
        name = str(tpl["name"])
        channel = str(tpl["channel"])
        existing = db.execute(
            select(NotificationTemplate).where(
                NotificationTemplate.name == name,
                NotificationTemplate.channel == channel,
            )
        ).scalar_one_or_none()
        if existing is not None:
            continue
        subject = tpl["subject"] if isinstance(tpl["subject"], str) else None
        body = str(tpl["body"])
        variables = extract_template_variables(subject=subject, body=body)
        db.add(
            NotificationTemplate(
                name=name,
                channel=channel,
                subject=subject,
                body=body,
                variables=variables,
                is_active=True,
                created_at=now,
                updated_at=now,
            )
        )
        created += 1
    if created > 0:
        db.commit()
    return created
