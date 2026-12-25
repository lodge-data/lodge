"""Ground elevation on the render read model: network_graph_projection_nodes.geo_z.

``entity_geo_positions.ground_elevation_m`` (0429) is placement TRUTH. This is
the RENDER copy of it, beside the ``geo_x``/``geo_y`` the same pass writes, so
the packed binary artifact can carry a third coordinate without joining
placements at pack time -- the geographic node select is already the hot query
behind every pan.

NULLABLE, and NULL here is not the same NULL as ``geo_x``'s. A node with no
``geo_x`` is unplaced and drawn nowhere. A node WITH ``geo_x`` and no ``geo_z``
is placed and its ground height is unknown, which is the ordinary state of a
deployment that configures no terrain source, and it packs as NaN rather than 0
because zero is a real elevation.

No index. Every reader of this column already reaches it through the
``geo_x IS NOT NULL`` partial indexes that serve the geographic selects, and
nothing filters or orders by elevation.

Revision ID: 0430
Revises: 0429
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0430"
down_revision = "0429"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "network_graph_projection_nodes",
        sa.Column("geo_z", sa.Float(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("network_graph_projection_nodes", "geo_z")
