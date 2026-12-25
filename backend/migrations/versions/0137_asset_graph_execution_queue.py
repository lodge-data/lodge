"""asset graph execution queue

Revision ID: 0137
Revises: 0136
Create Date: 2026-04-30
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0137"
down_revision = "0136"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "asset_graph_executions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("asset_key", sa.String(length=128), nullable=False),
        sa.Column("partition_key", sa.String(length=256), nullable=True),
        sa.Column("dedupe_key", sa.String(length=400), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("last_started_at", sa.DateTime(), nullable=True),
        sa.Column("last_finished_at", sa.DateTime(), nullable=True),
        sa.Column("next_attempt_at", sa.DateTime(), nullable=False),
        sa.Column("dead_lettered_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint("attempts >= 0", name="ck_asset_graph_execution_attempts_nonnegative"),
        sa.CheckConstraint(
            "max_attempts >= 1",
            name="ck_asset_graph_execution_max_attempts_positive",
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'dead_letter')",
            name="ck_asset_graph_execution_status",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dedupe_key", name="uq_asset_graph_execution_dedupe_key"),
    )
    op.create_index(
        "ix_asset_graph_executions_tenant_id",
        "asset_graph_executions",
        ["tenant_id"],
        unique=False,
    )
    op.create_index(
        "ix_asset_graph_executions_asset_key",
        "asset_graph_executions",
        ["asset_key"],
        unique=False,
    )
    op.create_index(
        "ix_asset_graph_executions_partition_key",
        "asset_graph_executions",
        ["partition_key"],
        unique=False,
    )
    op.create_index(
        "ix_asset_graph_executions_dedupe_key",
        "asset_graph_executions",
        ["dedupe_key"],
        unique=False,
    )
    op.create_index(
        "ix_asset_graph_executions_status",
        "asset_graph_executions",
        ["status"],
        unique=False,
    )
    op.create_index(
        "ix_asset_graph_executions_next_attempt_at",
        "asset_graph_executions",
        ["next_attempt_at"],
        unique=False,
    )
    op.create_index(
        "ix_asset_graph_executions_dead_lettered_at",
        "asset_graph_executions",
        ["dead_lettered_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_asset_graph_executions_dead_lettered_at", table_name="asset_graph_executions")
    op.drop_index("ix_asset_graph_executions_next_attempt_at", table_name="asset_graph_executions")
    op.drop_index("ix_asset_graph_executions_status", table_name="asset_graph_executions")
    op.drop_index("ix_asset_graph_executions_dedupe_key", table_name="asset_graph_executions")
    op.drop_index("ix_asset_graph_executions_partition_key", table_name="asset_graph_executions")
    op.drop_index("ix_asset_graph_executions_asset_key", table_name="asset_graph_executions")
    op.drop_index("ix_asset_graph_executions_tenant_id", table_name="asset_graph_executions")
    op.drop_table("asset_graph_executions")
