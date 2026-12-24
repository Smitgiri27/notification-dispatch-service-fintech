"""Initial schema: users, products, reservations, jobs, dead_letter_jobs, audit_logs, rate_limit_records.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-24 00:00:00
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from app.models.base import SQLITE_RETENTION_TRIGGER_STATEMENTS

revision: str = "0001_initial_schema"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("username", sa.String(length=100), nullable=False),
        sa.Column("full_name", sa.String(length=200), nullable=False, server_default=""),
        sa.Column("hashed_password", sa.String(length=255), nullable=False),
        sa.Column("role", sa.String(length=20), nullable=False, server_default="user"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retention_until", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("role IN ('user', 'admin')", name="ck_users_role"),
        sa.UniqueConstraint("email", name="uq_users_email"),
        sa.UniqueConstraint("username", name="uq_users_username"),
    )
    op.create_index("ix_users_email", "users", ["email"])
    op.create_index("ix_users_username", "users", ["username"])
    op.create_index("ix_users_created_at", "users", ["created_at"])
    op.create_index("ix_users_is_deleted", "users", ["is_deleted"])
    op.create_index("ix_users_deleted_at", "users", ["deleted_at"])
    op.create_index("ix_users_email_active", "users", ["email", "is_deleted"])
    op.create_index("ix_users_role", "users", ["role"])

    op.create_table(
        "products",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("sku", sa.String(length=128), nullable=False),
        sa.Column("name", sa.String(length=256), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("price", sa.Numeric(precision=12, scale=2), nullable=False, server_default="0.00"),
        sa.Column("total_stock", sa.Integer(), nullable=False),
        sa.Column("available_stock", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retention_until", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("total_stock >= 0", name="ck_products_total_stock_non_negative"),
        sa.CheckConstraint(
            "available_stock >= 0 AND available_stock <= total_stock",
            name="ck_products_available_stock_bounds",
        ),
        sa.CheckConstraint("price >= 0", name="ck_products_price_non_negative"),
        sa.CheckConstraint("status IN ('active', 'inactive', 'discontinued')", name="ck_products_status"),
        sa.UniqueConstraint("sku", name="uq_products_sku"),
    )
    op.create_index("ix_products_sku", "products", ["sku"])
    op.create_index("ix_products_created_at", "products", ["created_at"])
    op.create_index("ix_products_is_deleted", "products", ["is_deleted"])
    op.create_index("ix_products_deleted_at", "products", ["deleted_at"])
    op.create_index("ix_products_status_deleted", "products", ["status", "is_deleted"])
    op.create_index("ix_products_name", "products", ["name"])

    op.create_table(
        "reservations",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("product_id", sa.String(length=64), sa.ForeignKey("products.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("user_id", sa.String(length=64), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="active"),
        sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retention_until", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("quantity > 0", name="ck_reservations_quantity_positive"),
        sa.CheckConstraint(
            "status IN ('active', 'confirmed', 'expired', 'cancelled')",
            name="ck_reservations_status",
        ),
    )
    op.create_index("ix_reservations_product_id", "reservations", ["product_id"])
    op.create_index("ix_reservations_user_id", "reservations", ["user_id"])
    op.create_index("ix_reservations_status", "reservations", ["status"])
    op.create_index("ix_reservations_expires_at", "reservations", ["expires_at"])
    op.create_index("ix_reservations_created_at", "reservations", ["created_at"])
    op.create_index("ix_reservations_is_deleted", "reservations", ["is_deleted"])
    op.create_index("ix_reservations_deleted_at", "reservations", ["deleted_at"])
    op.create_index("ix_reservations_status_expires", "reservations", ["status", "expires_at"])
    op.create_index("ix_reservations_product_deleted", "reservations", ["product_id", "is_deleted"])
    op.create_index("ix_reservations_user_status", "reservations", ["user_id", "status"])

    op.create_table(
        "jobs",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("job_type", sa.String(length=100), nullable=False),
        sa.Column("channel", sa.String(length=32), nullable=False, server_default="rest_api"),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("result", sa.JSON(), nullable=True),
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_retries", sa.Integer(), nullable=False, server_default="5"),
        sa.Column("retry_history", sa.JSON(), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.String(length=64), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retention_until", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending', 'processing', 'completed', 'failed', 'dead_letter')",
            name="ck_jobs_status",
        ),
        sa.CheckConstraint(
            "channel IN ('rest_api', 'email', 'sms', 'webhook')",
            name="ck_jobs_channel",
        ),
        sa.CheckConstraint("retry_count >= 0", name="ck_jobs_retry_count_non_negative"),
        sa.CheckConstraint("max_retries >= 0", name="ck_jobs_max_retries_non_negative"),
        sa.UniqueConstraint("idempotency_key", name="uq_jobs_idempotency_key"),
    )
    op.create_index("ix_jobs_status", "jobs", ["status"])
    op.create_index("ix_jobs_next_retry_at", "jobs", ["next_retry_at"])
    op.create_index("ix_jobs_created_by", "jobs", ["created_by"])
    op.create_index("ix_jobs_created_at", "jobs", ["created_at"])
    op.create_index("ix_jobs_is_deleted", "jobs", ["is_deleted"])
    op.create_index("ix_jobs_deleted_at", "jobs", ["deleted_at"])
    op.create_index("ix_jobs_status_next_retry", "jobs", ["status", "next_retry_at"])
    op.create_index("ix_jobs_channel_status", "jobs", ["channel", "status"])
    op.create_index("ix_jobs_job_type", "jobs", ["job_type"])

    op.create_table(
        "dead_letter_jobs",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("original_job_id", sa.String(length=64), sa.ForeignKey("jobs.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("job_type", sa.String(length=100), nullable=False),
        sa.Column("channel", sa.String(length=32), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("failure_reason", sa.Text(), nullable=False),
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_retries", sa.Integer(), nullable=False, server_default="5"),
        sa.Column("retry_history", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="dead_letter"),
        sa.Column("failed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("retried_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retried_by", sa.String(length=64), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("retried_job_id", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retention_until", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('dead_letter', 'retried', 'resolved')",
            name="ck_dead_letter_jobs_status",
        ),
        sa.CheckConstraint(
            "channel IN ('rest_api', 'email', 'sms', 'webhook')",
            name="ck_dead_letter_jobs_channel",
        ),
    )
    op.create_index("ix_dead_letter_jobs_created_at", "dead_letter_jobs", ["created_at"])
    op.create_index("ix_dead_letter_jobs_is_deleted", "dead_letter_jobs", ["is_deleted"])
    op.create_index("ix_dead_letter_jobs_deleted_at", "dead_letter_jobs", ["deleted_at"])
    op.create_index("ix_dead_letter_status_channel", "dead_letter_jobs", ["status", "channel"])
    op.create_index("ix_dead_letter_original_job_id", "dead_letter_jobs", ["original_job_id"])

    op.create_table(
        "audit_logs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("entity_type", sa.String(length=64), nullable=False),
        sa.Column("entity_id", sa.String(length=64), nullable=False),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("actor_id", sa.String(length=64), nullable=True),
        sa.Column("actor_username", sa.String(length=100), nullable=True),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_audit_logs_entity", "audit_logs", ["entity_type", "entity_id"])
    op.create_index("ix_audit_logs_action", "audit_logs", ["action"])
    op.create_index("ix_audit_logs_actor", "audit_logs", ["actor_id"])
    op.create_index("ix_audit_logs_created_at", "audit_logs", ["created_at"])

    op.create_table(
        "rate_limit_records",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("channel", sa.String(length=32), nullable=False),
        sa.Column("subject_key", sa.String(length=200), nullable=False),
        sa.Column("window_start", sa.Integer(), nullable=False),
        sa.Column("window_seconds", sa.Integer(), nullable=False),
        sa.Column("request_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "channel",
            "subject_key",
            "window_start",
            name="uq_rate_limit_channel_subject_window",
        ),
    )
    op.create_index("ix_rate_limit_records_channel", "rate_limit_records", ["channel"])
    op.create_index("ix_rate_limit_records_created_at", "rate_limit_records", ["created_at"])
    op.create_index("ix_rate_limit_channel_expires", "rate_limit_records", ["channel", "expires_at"])

    # Install database-level 7-year retention and append-only audit triggers on SQLite.
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        for statement in SQLITE_RETENTION_TRIGGER_STATEMENTS:
            bind.execute(sa.text(statement))
    elif bind.dialect.name == "postgresql":
        bind.execute(
            sa.text(
                """
                CREATE OR REPLACE FUNCTION prevent_hard_delete()
                RETURNS trigger AS $$
                BEGIN
                    RAISE EXCEPTION 'Hard deletion of % is prohibited by 7-year retention policy', TG_TABLE_NAME;
                END;
                $$ LANGUAGE plpgsql;
                """
            )
        )
        for table in ("users", "products", "reservations", "jobs", "dead_letter_jobs"):
            bind.execute(
                sa.text(
                    f"""
                    CREATE TRIGGER trg_prevent_{table}_hard_delete
                    BEFORE DELETE ON {table}
                    FOR EACH ROW EXECUTE FUNCTION prevent_hard_delete();
                    """
                )
            )
        bind.execute(
            sa.text(
                """
                CREATE OR REPLACE FUNCTION prevent_audit_log_mutation()
                RETURNS trigger AS $$
                BEGIN
                    RAISE EXCEPTION 'audit_logs is append-only; % is prohibited', TG_OP;
                END;
                $$ LANGUAGE plpgsql;
                """
            )
        )
        bind.execute(
            sa.text(
                """
                CREATE TRIGGER trg_prevent_audit_logs_mutation
                BEFORE UPDATE OR DELETE ON audit_logs
                FOR EACH ROW EXECUTE FUNCTION prevent_audit_log_mutation();
                """
            )
        )


def downgrade() -> None:
    # NOTE: Downgrade exists only for empty/dev schema management.
    # Never run downgrade in production where 7-year retention applies.
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        for trigger in (
            "prevent_users_hard_delete",
            "prevent_products_hard_delete",
            "prevent_reservations_hard_delete",
            "prevent_jobs_hard_delete",
            "prevent_dead_letter_jobs_hard_delete",
            "prevent_audit_logs_update",
            "prevent_audit_logs_delete",
        ):
            bind.execute(sa.text(f"DROP TRIGGER IF EXISTS {trigger};"))
    op.drop_table("rate_limit_records")
    op.drop_table("audit_logs")
    op.drop_table("dead_letter_jobs")
    op.drop_table("jobs")
    op.drop_table("reservations")
    op.drop_table("products")
    op.drop_table("users")
