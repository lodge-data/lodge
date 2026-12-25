"""Index network graph projection windows.

Revision ID: 0216
Revises: 0215
Create Date: 2026-05-20 14:00:00.000000

Adds direction-specific edge indexes for projection-backed ego windows.
These keep ``Explore around`` requests bounded to indexed rows instead
of falling back to a full live graph materialization.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0216"
down_revision: Union[str, None] = "0215"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _index_exists(table: str, name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table(table):
        return False
    return name in {idx["name"] for idx in inspector.get_indexes(table)}


def _create_index_once(name: str, table: str, columns: list[str]) -> None:
    if not _index_exists(table, name):
        op.create_index(name, table, columns)


def _drop_index_if_exists(name: str, table: str) -> None:
    if _index_exists(table, name):
        op.drop_index(name, table_name=table)


def upgrade() -> None:
    _create_index_once(
        "ix_network_graph_projection_edges_projection_from_lod",
        "network_graph_projection_edges",
        ["projection_id", "from_entity_id", "lod_rank"],
    )
    _create_index_once(
        "ix_network_graph_projection_edges_projection_to_lod",
        "network_graph_projection_edges",
        ["projection_id", "to_entity_id", "lod_rank"],
    )


def downgrade() -> None:
    _drop_index_if_exists(
        "ix_network_graph_projection_edges_projection_to_lod",
        "network_graph_projection_edges",
    )
    _drop_index_if_exists(
        "ix_network_graph_projection_edges_projection_from_lod",
        "network_graph_projection_edges",
    )
