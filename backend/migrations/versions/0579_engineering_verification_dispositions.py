"""add append-only engineering verification dispositions

Revision ID: 0579
Revises: 0578
Create Date: 2026-09-20 04:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0579"
down_revision = "0578"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "engineering_verification_dispositions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_branch_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("operation_run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("criterion_id", sa.String(length=128), nullable=False),
        sa.Column("request_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("assessment_sha256", sa.String(length=64), nullable=False),
        sa.Column("decision", sa.String(length=24), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column(
            "closures",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("authority", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("reviewer_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "decided_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "decision IN ('accept','reject','request_revision')",
            name="ck_engineering_verification_disposition_decision",
        ),
        sa.CheckConstraint(
            "length(trim(rationale)) > 0",
            name="ck_engineering_verification_disposition_rationale",
        ),
        sa.CheckConstraint(
            "assessment_sha256 ~ '^[0-9a-f]{64}$'",
            name="ck_engineering_verification_disposition_assessment_hash",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(closures) = 'array'",
            name="ck_engineering_verification_disposition_closures",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(authority) = 'object'",
            name="ck_engineering_verification_disposition_authority",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["project_branch_id"], ["project_branches.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["operation_run_id"], ["ontology_operation_runs.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["reviewer_id"], ["users.id"], ondelete="SET NULL"),
    )
    op.create_index(
        "ix_engineering_verification_disposition_latest",
        "engineering_verification_dispositions",
        ["operation_run_id", "criterion_id", "decided_at", "id"],
    )
    op.create_index(
        "uq_engineering_verification_disposition_request",
        "engineering_verification_dispositions",
        ["operation_run_id", "criterion_id", "request_id", "project_branch_id"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    for column in ("tenant_id", "project_id", "operation_run_id", "reviewer_id"):
        op.create_index(
            f"ix_engineering_verification_dispositions_{column}",
            "engineering_verification_dispositions",
            [column],
        )
    op.create_index(
        "ix_engineering_verification_dispositions_branch",
        "engineering_verification_dispositions",
        ["project_branch_id"],
        postgresql_where=sa.text("project_branch_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_table("engineering_verification_dispositions")
