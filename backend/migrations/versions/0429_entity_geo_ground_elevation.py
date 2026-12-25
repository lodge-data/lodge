"""Ground elevation on entity_geo_positions.

deck.gl draws every mark on ONE plane, at the terrain height under the camera
CENTRE, so a facility standing on relief is drawn at the wrong height -- 160.5 m
of error and 34.5 px on screen, measured over 174 m of relief at Golden CO. The
fix needs the height of the ground under each mark, and this is the column it
lives in.

NULLABLE, WITH NO SERVER DEFAULT, and that is the load-bearing decision rather
than a convenience. Zero is a REAL elevation, so a default of 0 would not mean
"unknown" -- it would put every unsampled facility at sea level, which in
Colorado is 1,700 m underground, drawn confidently and wrongly. NULL is the only
value that means the elevation was never known, and every reader carries that
distinction rather than coalescing it.

Because the column is nullable with no default, the COPY trap that 0405 and 0428
had to defend against does not apply here: ``copy_insert_values`` omitting this
column produces NULL, which is exactly the correct value for a row nothing has
sampled yet. That is also what makes this migration safe to run ahead of the
code that populates it -- every existing row reads as "elevation unknown", which
is true.

The downgrade drops the column and with it every sampled value. That is
acceptable and is worth saying rather than leaving to be discovered: elevation
is DERIVED, not authored, so re-running the placement pass over a project
restores it from the same terrain source. Nothing an operator typed is lost.

Revision ID: 0429
Revises: 0428
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0429"
down_revision = "0428"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "entity_geo_positions",
        sa.Column("ground_elevation_m", sa.Float(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("entity_geo_positions", "ground_elevation_m")
