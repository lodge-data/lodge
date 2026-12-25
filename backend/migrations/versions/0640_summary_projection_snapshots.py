"""durable last-complete cohort summary projections

Revision ID: 0640
Revises: 0639
Create Date: 2026-10-09 18:30:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0640"
down_revision = "0639"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "summary_projection_snapshots",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_branch_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("shape_id", sa.String(length=64), nullable=False),
        sa.Column("revision", sa.String(length=64), nullable=False),
        sa.Column("cache_prefix", sa.Text(), nullable=False),
        sa.Column("index_payload", sa.LargeBinary(), nullable=True),
        sa.Column("summaries_payload", sa.LargeBinary(), nullable=True),
        sa.Column("payload_bytes", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_branch_id"], ["project_branches.id"], ondelete="CASCADE"),
    )
    for column in ("project_id", "project_branch_id", "tenant_id"):
        op.create_index(
            f"ix_summary_projection_snapshots_{column}", "summary_projection_snapshots", [column]
        )
    op.create_index(
        "uq_summary_projection_snapshots_shape",
        "summary_projection_snapshots",
        ["shape_id", "project_branch_id"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    # Tenant row-level security (0635) policed the tables that existed then;
    # a table created afterwards must install its own policy.
    connection = op.get_bind()
    for table in tenant_tables(connection):
        if table.name == "summary_projection_snapshots":
            for statement in install_statements(table):
                op.execute(statement)


def downgrade() -> None:
    op.drop_table("summary_projection_snapshots")
