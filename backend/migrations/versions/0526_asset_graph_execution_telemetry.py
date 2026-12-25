"""Persist live network graph projection stage telemetry.

Revision ID: 0526
Revises: 0525
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0526"
down_revision = "0525"
branch_labels = None
depends_on = None

TABLE = "asset_graph_executions"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("stage", sa.String(length=64), nullable=True))
    op.add_column(TABLE, sa.Column("active_stage_started_at", sa.DateTime(timezone=True)))
    op.add_column(TABLE, sa.Column("active_stage_heartbeat_at", sa.DateTime(timezone=True)))
    op.add_column(TABLE, sa.Column("cancel_requested_at", sa.DateTime(timezone=True)))
    op.add_column(
        TABLE,
        sa.Column("rows_processed", sa.BigInteger(), nullable=False, server_default="0"),
    )
    op.add_column(
        TABLE,
        sa.Column("rows_total", sa.BigInteger(), nullable=False, server_default="0"),
    )
    op.add_column(
        TABLE,
        sa.Column(
            "telemetry",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )


def downgrade() -> None:
    op.drop_column(TABLE, "telemetry")
    op.drop_column(TABLE, "rows_total")
    op.drop_column(TABLE, "rows_processed")
    op.drop_column(TABLE, "active_stage_heartbeat_at")
    op.drop_column(TABLE, "active_stage_started_at")
    op.drop_column(TABLE, "cancel_requested_at")
    op.drop_column(TABLE, "stage")
