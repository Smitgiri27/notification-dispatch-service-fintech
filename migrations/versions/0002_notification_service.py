"""Add micro-lending notification service tables and whatsapp channel support.

Revision ID: 0002_notification_service
Revises: 0001_initial_schema
Create Date: 2026-12-30
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0002_notification_service"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    is_sqlite = bind.dialect.name == "sqlite"

    op.create_table(
        "customers",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("full_name", sa.String(length=200), nullable=False),
        sa.Column("shop_name", sa.String(length=200), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("mobile_number", sa.String(length=32), nullable=False),
        sa.Column("whatsapp_number", sa.String(length=32), nullable=True),
        sa.Column("preferred_channel", sa.String(length=20), nullable=False, server_default="email"),
        sa.Column("account_status", sa.String(length=20), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retention_until", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "preferred_channel IN ('email', 'sms', 'whatsapp')",
            name="ck_customers_preferred_channel",
        ),
        sa.CheckConstraint(
            "account_status IN ('active', 'inactive', 'suspended')",
            name="ck_customers_account_status",
        ),
        sa.UniqueConstraint("email", name="uq_customers_email"),
    )
    op.create_index("ix_customers_email", "customers", ["email"], unique=True)
    op.create_index("ix_customers_mobile_number", "customers", ["mobile_number"])
    op.create_index("ix_customers_status_active", "customers", ["account_status", "is_deleted"])
    op.create_index("ix_customers_preferred_channel", "customers", ["preferred_channel"])
    op.create_index("ix_customers_created_at", "customers", ["created_at"])
    op.create_index("ix_customers_is_deleted", "customers", ["is_deleted"])
    op.create_index("ix_customers_deleted_at", "customers", ["deleted_at"])

    op.create_table(
        "notification_templates",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("channel", sa.String(length=20), nullable=False),
        sa.Column("subject", sa.String(length=255), nullable=True),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("variables", sa.JSON(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retention_until", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "channel IN ('email', 'sms', 'whatsapp')",
            name="ck_notification_templates_channel",
        ),
        sa.UniqueConstraint("name", "channel", name="uq_notification_templates_name_channel"),
    )
    op.create_index("ix_notification_templates_name", "notification_templates", ["name"])
    op.create_index("ix_notification_templates_channel", "notification_templates", ["channel"])
    op.create_index("ix_notification_templates_is_active", "notification_templates", ["is_active"])
    op.create_index(
        "ix_notification_templates_channel_active",
        "notification_templates",
        ["channel", "is_active"],
    )
    op.create_index("ix_notification_templates_created_at", "notification_templates", ["created_at"])
    op.create_index("ix_notification_templates_is_deleted", "notification_templates", ["is_deleted"])
    op.create_index("ix_notification_templates_deleted_at", "notification_templates", ["deleted_at"])

    op.create_table(
        "notifications",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("customer_id", sa.Integer(), sa.ForeignKey("customers.id", ondelete="RESTRICT"), nullable=False),
        sa.Column(
            "template_id",
            sa.Integer(),
            sa.ForeignKey("notification_templates.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("job_id", sa.String(length=64), sa.ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True),
        sa.Column("channel", sa.String(length=20), nullable=False),
        sa.Column("recipient", sa.String(length=255), nullable=False),
        sa.Column("rendered_subject", sa.String(length=255), nullable=True),
        sa.Column("rendered_message", sa.Text(), nullable=False),
        sa.Column("variables", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="queued"),
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_retries", sa.Integer(), nullable=False, server_default="5"),
        sa.Column("provider_name", sa.String(length=64), nullable=True),
        sa.Column("provider_message_id", sa.String(length=128), nullable=True),
        sa.Column("is_simulated", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True, unique=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("channel IN ('email', 'sms', 'whatsapp')", name="ck_notifications_channel"),
        sa.CheckConstraint(
            "status IN ('queued', 'processing', 'sent', 'failed', 'retrying', 'dead_letter')",
            name="ck_notifications_status",
        ),
        sa.CheckConstraint("retry_count >= 0", name="ck_notifications_retry_count_non_negative"),
        sa.CheckConstraint("max_retries >= 0", name="ck_notifications_max_retries_non_negative"),
    )
    op.create_index("ix_notifications_customer_id", "notifications", ["customer_id"])
    op.create_index("ix_notifications_template_id", "notifications", ["template_id"])
    op.create_index("ix_notifications_job_id", "notifications", ["job_id"])
    op.create_index("ix_notifications_channel", "notifications", ["channel"])
    op.create_index("ix_notifications_status", "notifications", ["status"])
    op.create_index("ix_notifications_channel_status", "notifications", ["channel", "status"])
    op.create_index("ix_notifications_customer_status", "notifications", ["customer_id", "status"])
    op.create_index("ix_notifications_status_created", "notifications", ["status", "created_at"])
    op.create_index("ix_notifications_created_at", "notifications", ["created_at"])

    op.create_table(
        "dead_letter_notifications",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "notification_id",
            sa.Integer(),
            sa.ForeignKey("notifications.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("job_id", sa.String(length=64), sa.ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True),
        sa.Column(
            "dead_letter_job_id",
            sa.String(length=64),
            sa.ForeignKey("dead_letter_jobs.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("channel", sa.String(length=20), nullable=False),
        sa.Column("failure_reason", sa.Text(), nullable=False),
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="dead_letter"),
        sa.Column("failed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("retried_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retried_by", sa.String(length=64), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("retried_job_id", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("channel IN ('email', 'sms', 'whatsapp')", name="ck_dlq_notifications_channel"),
        sa.CheckConstraint(
            "status IN ('dead_letter', 'retried', 'resolved')",
            name="ck_dlq_notifications_status",
        ),
    )
    op.create_index(
        "ix_dlq_notifications_status_channel",
        "dead_letter_notifications",
        ["status", "channel"],
    )
    op.create_index(
        "ix_dlq_notifications_notification_id",
        "dead_letter_notifications",
        ["notification_id"],
    )
    op.create_index("ix_dlq_notifications_channel", "dead_letter_notifications", ["channel"])
    op.create_index("ix_dlq_notifications_status", "dead_letter_notifications", ["status"])
    op.create_index("ix_dlq_notifications_created_at", "dead_letter_notifications", ["created_at"])

    # Expand channel CHECK constraint on existing jobs and dead_letter_jobs to include 'whatsapp'.
    if is_sqlite:
        with op.batch_alter_table("jobs") as batch_op:
            batch_op.drop_constraint("ck_jobs_channel", type_="check")
            batch_op.create_check_constraint(
                "ck_jobs_channel",
                "channel IN ('rest_api', 'email', 'sms', 'webhook', 'whatsapp')",
            )
        with op.batch_alter_table("dead_letter_jobs") as batch_op:
            batch_op.drop_constraint("ck_dead_letter_jobs_channel", type_="check")
            batch_op.create_check_constraint(
                "ck_dead_letter_jobs_channel",
                "channel IN ('rest_api', 'email', 'sms', 'webhook', 'whatsapp')",
            )
        op.execute(
            """
            CREATE TRIGGER IF NOT EXISTS prevent_customers_hard_delete
            BEFORE DELETE ON customers
            BEGIN
                SELECT RAISE(ABORT, 'Hard deletion of customers is prohibited by 7-year retention policy');
            END;
            """
        )
        op.execute(
            """
            CREATE TRIGGER IF NOT EXISTS prevent_notification_templates_hard_delete
            BEFORE DELETE ON notification_templates
            BEGIN
                SELECT RAISE(ABORT, 'Hard deletion of notification_templates is prohibited by 7-year retention policy');
            END;
            """
        )
    else:
        op.drop_constraint("ck_jobs_channel", "jobs", type_="check")
        op.create_check_constraint(
            "ck_jobs_channel",
            "jobs",
            "channel IN ('rest_api', 'email', 'sms', 'webhook', 'whatsapp')",
        )
        op.drop_constraint("ck_dead_letter_jobs_channel", "dead_letter_jobs", type_="check")
        op.create_check_constraint(
            "ck_dead_letter_jobs_channel",
            "dead_letter_jobs",
            "channel IN ('rest_api', 'email', 'sms', 'webhook', 'whatsapp')",
        )


def downgrade() -> None:
    bind = op.get_bind()
    is_sqlite = bind.dialect.name == "sqlite"

    if is_sqlite:
        op.execute("DROP TRIGGER IF EXISTS prevent_notification_templates_hard_delete;")
        op.execute("DROP TRIGGER IF EXISTS prevent_customers_hard_delete;")

    op.drop_table("dead_letter_notifications")
    op.drop_table("notifications")
    op.drop_table("notification_templates")
    op.drop_table("customers")

    if is_sqlite:
        with op.batch_alter_table("dead_letter_jobs") as batch_op:
            batch_op.drop_constraint("ck_dead_letter_jobs_channel", type_="check")
            batch_op.create_check_constraint(
                "ck_dead_letter_jobs_channel",
                "channel IN ('rest_api', 'email', 'sms', 'webhook')",
            )
        with op.batch_alter_table("jobs") as batch_op:
            batch_op.drop_constraint("ck_jobs_channel", type_="check")
            batch_op.create_check_constraint(
                "ck_jobs_channel",
                "channel IN ('rest_api', 'email', 'sms', 'webhook')",
            )
    else:
        op.drop_constraint("ck_dead_letter_jobs_channel", "dead_letter_jobs", type_="check")
        op.create_check_constraint(
            "ck_dead_letter_jobs_channel",
            "dead_letter_jobs",
            "channel IN ('rest_api', 'email', 'sms', 'webhook')",
        )
        op.drop_constraint("ck_jobs_channel", "jobs", type_="check")
        op.create_check_constraint(
            "ck_jobs_channel",
            "jobs",
            "channel IN ('rest_api', 'email', 'sms', 'webhook')",
        )
