"""Add immutable, content-hashed spatial world snapshots."""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0455"
down_revision: Union[str, None] = "0454"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "spatial_world_snapshots",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_branch_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("site_model_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("captured_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("source_operation_run_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("label", sa.String(length=256), nullable=True),
        sa.Column("schema_version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("entity_count", sa.Integer(), nullable=False),
        sa.Column("relationship_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "snapshot",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.CheckConstraint(
            "schema_version > 0",
            name="ck_spatial_world_snapshot_schema_version",
        ),
        sa.CheckConstraint(
            "entity_count >= 1 AND relationship_count >= 0",
            name="ck_spatial_world_snapshot_counts",
        ),
        sa.CheckConstraint(
            "content_hash ~ '^[0-9a-f]{64}$'",
            name="ck_spatial_world_snapshot_content_hash",
        ),
        sa.ForeignKeyConstraint(
            ["project_branch_id"],
            ["project_branches.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["site_model_id"],
            ["site_model_versions.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["captured_by"],
            ["users.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["source_operation_run_id"],
            ["ontology_operation_runs.id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_spatial_world_snapshot_model_captured",
        "spatial_world_snapshots",
        ["site_model_id", "captured_at"],
    )
    op.create_index(
        "ix_spatial_world_snapshot_project_captured",
        "spatial_world_snapshots",
        ["tenant_id", "project_id", "captured_at"],
    )
    op.create_index(
        "ix_spatial_world_snapshots_project_branch_id",
        "spatial_world_snapshots",
        ["project_branch_id"],
        postgresql_where=sa.text("project_branch_id IS NOT NULL"),
    )
    op.create_index(
        "ix_spatial_world_snapshots_source_operation_run_id",
        "spatial_world_snapshots",
        ["source_operation_run_id"],
    )


def downgrade() -> None:
    op.drop_table("spatial_world_snapshots")
