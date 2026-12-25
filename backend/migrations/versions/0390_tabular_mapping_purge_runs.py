"""Add durable tabular mapping purge runs.

Revision ID: 0390
Revises: 0389
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0390"
down_revision: Union[str, None] = "0389"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "tabular_ontology_mapping_purge_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("mapping_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("datatable_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("mapping_name", sa.String(length=256), nullable=False),
        sa.Column("requested_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("dry_run", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="queued"),
        sa.Column("stage", sa.String(length=64), nullable=False, server_default="queued"),
        sa.Column(
            "progress",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "counts",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_requested_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("lease_token", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["requested_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["cancel_requested_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_tabular_mapping_purge_project",
        "tabular_ontology_mapping_purge_runs",
        ["project_id", "created_at"],
    )
    op.create_index(
        "ix_tabular_mapping_purge_mapping",
        "tabular_ontology_mapping_purge_runs",
        ["mapping_id", "created_at"],
    )
    op.create_index(
        "ix_tabular_mapping_purge_status",
        "tabular_ontology_mapping_purge_runs",
        ["status", "lease_expires_at"],
    )
    op.create_index(
        op.f("ix_tabular_ontology_mapping_purge_runs_created_at"),
        "tabular_ontology_mapping_purge_runs",
        ["created_at"],
    )
    op.create_index(
        op.f("ix_tabular_ontology_mapping_purge_runs_updated_at"),
        "tabular_ontology_mapping_purge_runs",
        ["updated_at"],
    )
    op.create_index(
        op.f("ix_tabular_ontology_mapping_purge_runs_tenant_id"),
        "tabular_ontology_mapping_purge_runs",
        ["tenant_id"],
    )


def downgrade() -> None:
    op.drop_table("tabular_ontology_mapping_purge_runs")
