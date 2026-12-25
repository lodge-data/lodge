"""create asset_health metrics table

Revision ID: 0047
Revises: 0046
Create Date: 2026-04-18 19:40:00.000000

Polymorphic ``(asset_kind, asset_id, metric_name) → value`` table.
One row per asset per metric — the unique constraint makes
re-computation an upsert, not an append, so the table never grows
past ``#assets × #metrics``. See ``backend/models/asset_health.py``
for the design rationale.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0047"
down_revision: Union[str, None] = "0046"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("asset_health"):
        return
    op.create_table(
        "asset_health",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("asset_kind", sa.String(length=64), nullable=False),
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("metric_name", sa.String(length=64), nullable=False),
        sa.Column("value", JSONB(), nullable=True),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=False),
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
    # Dedup on (tenant, asset, metric). ``postgresql_nulls_not_distinct``
    # means two NULL tenants still collide on the same asset+metric —
    # which is what we want pre-Phase-15 (the tenant column is nullable
    # but single-tenant for now).
    op.create_index(
        "uq_asset_health_asset_metric",
        "asset_health",
        ["tenant_id", "asset_kind", "asset_id", "metric_name"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    # Dashboard hot path: fetch all metrics for one asset.
    op.create_index(
        "ix_asset_health_asset",
        "asset_health",
        ["tenant_id", "asset_kind", "asset_id"],
    )
    # Cross-asset summaries: every asset that has metric X.
    op.create_index(
        "ix_asset_health_metric",
        "asset_health",
        ["tenant_id", "metric_name"],
    )
    op.create_index(
        "ix_asset_health_tenant_id",
        "asset_health",
        ["tenant_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_asset_health_tenant_id", table_name="asset_health")
    op.drop_index("ix_asset_health_metric", table_name="asset_health")
    op.drop_index("ix_asset_health_asset", table_name="asset_health")
    op.drop_index("uq_asset_health_asset_metric", table_name="asset_health")
    op.drop_table("asset_health")
