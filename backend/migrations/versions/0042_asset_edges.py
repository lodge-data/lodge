"""create asset_edges table

Revision ID: 0042
Revises: 0041
Create Date: 2026-04-18 17:00:00.000000

Explicit lineage storage: one row per directed (upstream,
downstream) edge between any two assets. Dedup constraint on the
endpoint+type tuple makes worker emission idempotent. Two
composite indexes — one keyed on the upstream side, one on the
downstream side — cover both directions of traversal without a
per-row scan.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0042"
down_revision: Union[str, None] = "0041"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("asset_edges"):
        return
    op.create_table(
        "asset_edges",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("upstream_kind", sa.String(length=64), nullable=False),
        sa.Column("upstream_id", sa.Uuid(), nullable=False),
        sa.Column("downstream_kind", sa.String(length=64), nullable=False),
        sa.Column("downstream_id", sa.Uuid(), nullable=False),
        sa.Column("edge_type", sa.String(length=32), nullable=False),
        sa.Column("edge_metadata", JSONB(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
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
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.UniqueConstraint(
            "tenant_id",
            "upstream_kind",
            "upstream_id",
            "downstream_kind",
            "downstream_id",
            "edge_type",
            name="uq_asset_edge_endpoints_type",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index("ix_asset_edges_tenant_id", "asset_edges", ["tenant_id"])
    op.create_index("ix_asset_edges_created_by", "asset_edges", ["created_by"])
    op.create_index(
        "ix_asset_edges_downstream",
        "asset_edges",
        ["downstream_kind", "downstream_id"],
    )
    op.create_index(
        "ix_asset_edges_upstream",
        "asset_edges",
        ["upstream_kind", "upstream_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_asset_edges_upstream", table_name="asset_edges")
    op.drop_index("ix_asset_edges_downstream", table_name="asset_edges")
    op.drop_index("ix_asset_edges_created_by", table_name="asset_edges")
    op.drop_index("ix_asset_edges_tenant_id", table_name="asset_edges")
    op.drop_table("asset_edges")
