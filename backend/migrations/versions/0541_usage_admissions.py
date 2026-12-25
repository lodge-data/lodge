"""Durable resource reservations and payer attribution.

Revision ID: 0541
Revises: 0540
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0541"
down_revision = "0540"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "token_usage", sa.Column("payer", sa.String(16), nullable=False, server_default="lodge")
    )
    op.add_column("token_usage", sa.Column("admission_id", sa.Uuid(), nullable=True))
    op.create_unique_constraint("uq_token_usage_admission", "token_usage", ["admission_id"])
    op.create_table(
        "usage_balances",
        sa.Column("scope", sa.String(48), primary_key=True),
        sa.Column("metric", sa.String(64), primary_key=True),
        sa.Column("payer", sa.String(16), primary_key=True),
        sa.Column("pending", sa.BigInteger(), nullable=False),
        sa.Column("active", sa.BigInteger(), nullable=False),
        sa.Column("windows", postgresql.JSONB(), nullable=False),
    )
    op.create_table(
        "usage_admissions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("operation_id", sa.Uuid(), nullable=False),
        sa.Column("metric", sa.String(64), nullable=False),
        sa.Column("reserved", sa.BigInteger(), nullable=False),
        sa.Column("actual", sa.BigInteger(), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("payer", sa.String(16), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("settled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("details", postgresql.JSONB(), nullable=False),
        sa.CheckConstraint(
            "reserved >= 0 AND (actual IS NULL OR actual >= 0)", name="ck_usage_admission_quantity"
        ),
        sa.CheckConstraint(
            "status IN ('reserved','completed','failed','uncertain')",
            name="ck_usage_admission_status",
        ),
    )
    op.create_index(
        "ix_usage_admission_scope", "usage_admissions", ["tenant_id", "metric", "started_at"]
    )
    op.create_index(
        "uq_usage_admission_operation", "usage_admissions", ["operation_id", "metric"], unique=True
    )
    op.create_index("ix_usage_admissions_tenant_id", "usage_admissions", ["tenant_id"])
    op.create_index("ix_usage_admissions_operation_id", "usage_admissions", ["operation_id"])


def downgrade() -> None:
    op.drop_constraint("uq_token_usage_admission", "token_usage", type_="unique")
    op.drop_column("token_usage", "admission_id")
    op.drop_column("token_usage", "payer")
    op.drop_table("usage_admissions")
    op.drop_table("usage_balances")
