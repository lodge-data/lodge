"""add durable engineering verification refresh state

Revision ID: 0580
Revises: 0579
Create Date: 2026-09-20 06:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0580"
down_revision = "0579"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "engineering_verification_refresh_states",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_branch_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("operation_run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("assessment_sha256", sa.String(length=64), nullable=False),
        sa.Column("refresh_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("last_event_fingerprint", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column(
            "reasons",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "checked_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("next_check_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('current','refresh_required')",
            name="ck_engineering_verification_refresh_status",
        ),
        sa.CheckConstraint(
            "assessment_sha256 ~ '^[0-9a-f]{64}$'",
            name="ck_engineering_verification_refresh_assessment_hash",
        ),
        sa.CheckConstraint(
            "refresh_fingerprint ~ '^[0-9a-f]{64}$'",
            name="ck_engineering_verification_refresh_fingerprint",
        ),
        sa.CheckConstraint(
            "last_event_fingerprint IS NULL OR last_event_fingerprint ~ '^[0-9a-f]{64}$'",
            name="ck_engineering_verification_refresh_event_fingerprint",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(reasons) = 'array'",
            name="ck_engineering_verification_refresh_reasons",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_branch_id"], ["project_branches.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["operation_run_id"], ["ontology_operation_runs.id"], ondelete="CASCADE"
        ),
    )
    op.create_index(
        "uq_engineering_verification_refresh_state_run",
        "engineering_verification_refresh_states",
        ["operation_run_id", "project_branch_id"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.create_index(
        "ix_engineering_verification_refresh_due",
        "engineering_verification_refresh_states",
        ["project_branch_id", "next_check_at"],
    )
    for column in ("tenant_id", "project_id", "operation_run_id", "next_check_at"):
        op.create_index(
            f"ix_engineering_verification_refresh_states_{column}",
            "engineering_verification_refresh_states",
            [column],
        )
    op.create_index(
        "ix_engineering_verification_refresh_states_branch",
        "engineering_verification_refresh_states",
        ["project_branch_id"],
        postgresql_where=sa.text("project_branch_id IS NOT NULL"),
    )
    op.create_index(
        "ix_ontology_operation_run_verification_refresh",
        "ontology_operation_runs",
        ["project_branch_id", "updated_at", "id"],
        postgresql_where=sa.text(
            "status IN ('succeeded','failed') AND "
            "result['resource_task']['external_task']['verification_assessment'] "
            "->> 'schema' = 'lodge.engineering-verification-assessment.v1'"
        ),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_ontology_operation_run_verification_refresh",
        table_name="ontology_operation_runs",
        if_exists=True,
    )
    op.drop_table("engineering_verification_refresh_states")
