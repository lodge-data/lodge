"""Spatial index on network graph projection nodes for viewport windowing.

Viewport-streamed rendering loads the top nodes by importance INSIDE the
visible bounding box, so a graph larger than a single render budget can be
navigated by panning/zooming. That window query filters
``network_graph_projection_nodes`` by ``projection_id`` and an ``x``/``y``
range, then orders by ``lod_rank``. Without an index on the coordinates a
selective (zoomed-in) box still scans the whole projection; this composite
btree makes the bbox filter cheap.

Additive and backfill-free: a new index over existing columns.

Revision ID: 0320
Revises: 0319
"""

from alembic import op

revision = "0320"
down_revision = "0319"
branch_labels = None
depends_on = None

_INDEX_NAME = "ix_network_graph_projection_nodes_projection_spatial"
_TABLE_NAME = "network_graph_projection_nodes"


def upgrade() -> None:
    op.create_index(
        _INDEX_NAME,
        _TABLE_NAME,
        ["projection_id", "x", "y"],
    )


def downgrade() -> None:
    op.drop_index(_INDEX_NAME, table_name=_TABLE_NAME)
