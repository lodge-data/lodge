"""create quality_runs history table

Revision ID: 0049
Revises: 0048
Create Date: 2026-04-18 20:25:00.000000

Append-only history of rule evaluations. See
``backend/models/quality_run.py`` for rationale. The FK to
``data_quality_rules`` is ``ON DELETE SET NULL`` so rule deletion
leaves the history readable.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0049"
down_revision: Union[str, None] = "0048"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("quality_runs"):
        return
    op.create_table(
        "quality_runs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "rule_id",
            sa.Uuid(),
            sa.ForeignKey("data_quality_rules.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("rule_name", sa.String(length=128), nullable=False),
        sa.Column("rule_type", sa.String(length=64), nullable=False),
        sa.Column("asset_kind", sa.String(length=64), nullable=False),
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("outcome", sa.String(length=16), nullable=False),
        sa.Column("metric", JSONB(), nullable=True),
        sa.Column("message", sa.String(length=1024), nullable=True),
        sa.Column("ran_at", sa.DateTime(timezone=True), nullable=False),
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
    )
    op.create_index(
        "ix_quality_run_rule_time",
        "quality_runs",
        ["rule_id", "ran_at"],
    )
    op.create_index(
        "ix_quality_run_tenant_outcome_time",
        "quality_runs",
        ["tenant_id", "outcome", "ran_at"],
    )
    op.create_index(
        "ix_quality_run_asset_time",
        "quality_runs",
        ["tenant_id", "asset_kind", "asset_id", "ran_at"],
    )
    op.create_index(
        "ix_quality_run_tenant_id",
        "quality_runs",
        ["tenant_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_quality_run_tenant_id", table_name="quality_runs")
    op.drop_index("ix_quality_run_asset_time", table_name="quality_runs")
    op.drop_index("ix_quality_run_tenant_outcome_time", table_name="quality_runs")
    op.drop_index("ix_quality_run_rule_time", table_name="quality_runs")
    op.drop_table("quality_runs")
