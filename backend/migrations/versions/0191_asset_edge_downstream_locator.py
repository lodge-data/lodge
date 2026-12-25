"""add downstream locator to lineage edges

Revision ID: 0191
Revises: 0190
Create Date: 2026-05-14 12:00:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0191"
down_revision: Union[str, None] = "0190"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "asset_edges",
        sa.Column("downstream_locator", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.drop_constraint("uq_asset_edge_endpoints_type", "asset_edges", type_="unique")
    op.create_unique_constraint(
        "uq_asset_edge_endpoints_type",
        "asset_edges",
        [
            "tenant_id",
            "upstream_kind",
            "upstream_id",
            "downstream_kind",
            "downstream_id",
            "edge_type",
            "locator",
            "downstream_locator",
        ],
        postgresql_nulls_not_distinct=True,
    )


def downgrade() -> None:
    op.drop_constraint("uq_asset_edge_endpoints_type", "asset_edges", type_="unique")
    op.create_unique_constraint(
        "uq_asset_edge_endpoints_type",
        "asset_edges",
        [
            "tenant_id",
            "upstream_kind",
            "upstream_id",
            "downstream_kind",
            "downstream_id",
            "edge_type",
        ],
        postgresql_nulls_not_distinct=True,
    )
    op.drop_column("asset_edges", "downstream_locator")
