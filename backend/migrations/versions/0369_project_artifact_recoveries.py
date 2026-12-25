"""Track durable project artifact recovery jobs.

Revision ID: 0369
Revises: 0368
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0369"
down_revision = "0368"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "project_artifact_recoveries",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("target_project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("requested_by", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("manifest", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "progress",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("result", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("error_text", sa.Text(), nullable=True),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["requested_by"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_project_artifact_recoveries_target_project_id",
        "project_artifact_recoveries",
        ["target_project_id"],
    )
    op.create_index(
        "ix_project_artifact_recoveries_tenant_id",
        "project_artifact_recoveries",
        ["tenant_id"],
    )
    op.create_index(
        "ix_project_artifact_recoveries_status",
        "project_artifact_recoveries",
        ["status"],
    )
    op.create_index(
        "ix_project_artifact_recoveries_cancel_requested",
        "project_artifact_recoveries",
        ["cancel_requested"],
    )
    op.create_index(
        "uq_project_artifact_recoveries_one_active_per_project",
        "project_artifact_recoveries",
        ["target_project_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued', 'running', 'cancelling')"),
    )


def downgrade() -> None:
    op.drop_table("project_artifact_recoveries")
