"""Declared motion: entity_type_definitions.geo_track_binding.

``geo_binding`` declares where an entity of a type IS. This declares how it
MOVED: which two time-series properties carry latitude and longitude, so a
truck's or a vessel's route can be read back out of the telematics export it
already arrived in.

Deliberately a declaration and NOT a placement-history table. ``entity_geo_positions``
is a derived sidecar rebuilt on every property write, so a history fed from it
would record when Lodge recomputed a placement rather than when the asset moved
-- re-materializing a 175k roster would emit 175k identical "position changes"
at one instant -- and it could not represent motion that predates Lodge, which
is exactly the history a distributor already has. The observations live in the
source DataTable and are read through ``entity_timeseries_property_refs``.

The server_default is on the DB column, not only in the ORM. COPY-based bulk
writers (``core/io/postgres_copy.copy_insert_values``) omit columns they were
not handed, and a NOT NULL column whose default exists only in the model fails
that COPY with a NotNullViolation. Same reason 0405 set it for ``geo_binding``.

Revision ID: 0428
Revises: 0427
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0428"
down_revision = "0427"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "entity_type_definitions",
        sa.Column(
            "geo_track_binding",
            JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("entity_type_definitions", "geo_track_binding")
