"""Durable completed entity briefs, isolated by tenant and branch.

Revision ID: 0663
Revises: 0662
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0663"
down_revision = "0662"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "entity_brief_snapshots",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_branch_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("entity_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("request_key", sa.String(length=64), nullable=False),
        sa.Column("config_key", sa.String(length=64), nullable=False),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=False),
        sa.Column("refresh_cutoff", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["entity_id"], ["entities.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_branch_id"], ["project_branches.id"], ondelete="CASCADE"),
    )
    for column in ("project_id", "project_branch_id", "tenant_id", "entity_id"):
        op.create_index(f"ix_entity_brief_snapshots_{column}", "entity_brief_snapshots", [column])
    op.create_index(
        "uq_entity_brief_snapshot_entity",
        "entity_brief_snapshots",
        ["entity_id", "project_branch_id"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.create_index(
        "uq_entity_brief_snapshot_request",
        "entity_brief_snapshots",
        ["request_key", "project_branch_id"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    # Tenant row-level security (0635) policed the tables that existed then;
    # a table created afterwards must install its own policy.
    connection = op.get_bind()
    for table in tenant_tables(connection):
        if table.name == "entity_brief_snapshots":
            for statement in install_statements(table):
                op.execute(statement)


def downgrade() -> None:
    op.drop_table("entity_brief_snapshots")
