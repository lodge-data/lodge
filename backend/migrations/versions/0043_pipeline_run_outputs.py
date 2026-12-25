"""create pipeline_run_outputs table

Revision ID: 0043
Revises: 0042
Create Date: 2026-04-18 17:30:00.000000

One row per ``(pipeline_run_id, asset_kind, asset_id)`` — binds
pipeline runs to the assets they materialized. ``materialization_event_id``
is nullable so rows can exist before an event-stream cross-reference
is available.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0043"
down_revision: Union[str, None] = "0042"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("pipeline_run_outputs"):
        return
    op.create_table(
        "pipeline_run_outputs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("pipeline_run_id", sa.Uuid(), nullable=False),
        sa.Column("asset_kind", sa.String(length=64), nullable=False),
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("materialization_event_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(["pipeline_run_id"], ["pipeline_runs.id"]),
        sa.UniqueConstraint(
            "pipeline_run_id",
            "asset_kind",
            "asset_id",
            name="uq_pipeline_run_output_run_asset",
        ),
    )
    op.create_index(
        "ix_pipeline_run_outputs_tenant_id",
        "pipeline_run_outputs",
        ["tenant_id"],
    )
    op.create_index(
        "ix_pipeline_run_outputs_pipeline_run_id",
        "pipeline_run_outputs",
        ["pipeline_run_id"],
    )
    op.create_index(
        "ix_pipeline_run_outputs_asset",
        "pipeline_run_outputs",
        ["asset_kind", "asset_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_pipeline_run_outputs_asset", table_name="pipeline_run_outputs")
    op.drop_index(
        "ix_pipeline_run_outputs_pipeline_run_id",
        table_name="pipeline_run_outputs",
    )
    op.drop_index(
        "ix_pipeline_run_outputs_tenant_id",
        table_name="pipeline_run_outputs",
    )
    op.drop_table("pipeline_run_outputs")
