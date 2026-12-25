"""Drop unused projection edge relationship uniqueness index.

Revision ID: 0244
Revises: 0243
Create Date: 2026-06-02 09:00:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0244"
down_revision: Union[str, None] = "0243"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _index_exists(table: str, name: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table(table):
        return False
    return name in {idx["name"] for idx in inspector.get_indexes(table)}


def _has_table(table: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(table)


def upgrade() -> None:
    if _index_exists(
        "network_graph_projection_edges",
        "uq_network_graph_projection_edges_projection_relationship",
    ):
        op.drop_index(
            "uq_network_graph_projection_edges_projection_relationship",
            table_name="network_graph_projection_edges",
        )


def downgrade() -> None:
    if not _has_table("network_graph_projection_edges"):
        return
    if not _index_exists(
        "network_graph_projection_edges",
        "uq_network_graph_projection_edges_projection_relationship",
    ):
        op.create_index(
            "uq_network_graph_projection_edges_projection_relationship",
            "network_graph_projection_edges",
            ["projection_id", "relationship_id"],
            unique=True,
        )
