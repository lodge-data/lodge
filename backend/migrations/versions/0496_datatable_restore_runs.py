"""Add durable DataTable restore runs.

Revision ID: 0496
Revises: 0495
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0496"
down_revision: Union[str, None] = "0495"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "data_table_transactions",
        sa.Column("effective_row_count", sa.BigInteger(), nullable=True),
    )
    op.create_table(
        "data_table_restore_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("project_branch_id", sa.Uuid(), nullable=True),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("datatable_id", sa.Uuid(), nullable=False),
        sa.Column("source_transaction_id", sa.Uuid(), nullable=False),
        sa.Column("restored_transaction_id", sa.Uuid(), nullable=True),
        sa.Column("requested_by", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column(
            "progress",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("error_text", sa.Text(), nullable=True),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["project_branch_id"], ["project_branches.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["datatable_id"], ["data_tables.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["source_transaction_id"],
            ["data_table_transactions.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["restored_transaction_id"],
            ["data_table_transactions.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(["requested_by"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_data_table_restore_runs_tenant_id",
        "data_table_restore_runs",
        ["tenant_id"],
    )
    op.create_index(
        "ix_data_table_restore_runs_project_branch_id",
        "data_table_restore_runs",
        ["project_branch_id"],
    )
    op.create_index(
        "ix_data_table_restore_runs_project_id",
        "data_table_restore_runs",
        ["project_id"],
    )
    op.create_index(
        "ix_data_table_restore_runs_datatable_id",
        "data_table_restore_runs",
        ["datatable_id"],
    )
    op.create_index("ix_data_table_restore_runs_status", "data_table_restore_runs", ["status"])
    op.create_index(
        "ix_data_table_restore_runs_cancel_requested",
        "data_table_restore_runs",
        ["cancel_requested"],
    )
    op.create_index(
        "uq_data_table_restore_runs_active",
        "data_table_restore_runs",
        ["datatable_id", "project_branch_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued', 'running', 'cancelling')"),
        postgresql_nulls_not_distinct=True,
    )


def downgrade() -> None:
    op.drop_index("uq_data_table_restore_runs_active", table_name="data_table_restore_runs")
    op.drop_table("data_table_restore_runs")
    op.drop_column("data_table_transactions", "effective_row_count")
