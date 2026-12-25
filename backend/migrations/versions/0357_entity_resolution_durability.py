"""Add durable entity-resolution leases and scorer checkpoints.

Revision ID: 0357
Revises: 0356
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0357"
down_revision = "0356"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "entity_resolution_run_leases",
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("lease_token", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempt_count", sa.Integer(), server_default="1", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["run_id"], ["entity_resolution_runs.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("run_id"),
    )
    op.create_index(
        "ix_entity_resolution_run_leases_lease_token",
        "entity_resolution_run_leases",
        ["lease_token"],
    )
    op.create_index(
        "ix_entity_resolution_run_leases_expires_at",
        "entity_resolution_run_leases",
        ["expires_at"],
    )

    op.create_table(
        "entity_resolution_checkpoints",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("producer_run_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("checkpoint_kind", sa.String(length=48), nullable=False),
        sa.Column("input_digest", sa.String(length=64), nullable=False),
        sa.Column("artifact_key", sa.Text(), nullable=False),
        sa.Column("artifact_sha256", sa.String(length=64), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("metadata_json", postgresql.JSONB(), server_default="{}", nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["producer_run_id"], ["entity_resolution_runs.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_entity_resolution_checkpoints_tenant_id",
        "entity_resolution_checkpoints",
        ["tenant_id"],
    )
    op.create_index(
        "ix_entity_resolution_checkpoint_producer_run",
        "entity_resolution_checkpoints",
        ["producer_run_id"],
    )
    op.create_index(
        "ix_entity_resolution_checkpoint_project_kind",
        "entity_resolution_checkpoints",
        ["tenant_id", "project_id", "checkpoint_kind"],
    )
    op.create_index(
        "uq_entity_resolution_checkpoint_input",
        "entity_resolution_checkpoints",
        ["tenant_id", "project_id", "checkpoint_kind", "input_digest"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )


def downgrade() -> None:
    op.drop_table("entity_resolution_checkpoints")
    op.drop_table("entity_resolution_run_leases")
