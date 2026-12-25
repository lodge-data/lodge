"""Declared geographic placement: a binding on the type, a position sidecar.

Two pieces of one idea. ``entity_type_definitions.geo_binding`` declares HOW an
entity of a type gets a position (which properties hold latitude and longitude,
or which property holds a geometry). ``entity_geo_positions`` is where that
declaration is RESOLVED to a coordinate, one row per entity per branch scope.

Placement is never sniffed from property names at query time, and an entity
that cannot be placed keeps a row saying why rather than disappearing from the
map with no explanation -- the per-type placement report reads exactly that.

No PostGIS. Migration 0177 catches ``NotSupportedError`` on the extension and
continues, so it may legitimately be absent; a required PostGIS read path would
make the geographic pane undeployable on stock Postgres. A btree on the
representative point serves the bounding-box candidate query and shapely
refines exactly, in Python, over an already-capped candidate set.

Revision ID: 0403
Revises: 0402
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0405"
down_revision = "0404"
branch_labels = None
depends_on = None

_TABLE = "entity_geo_positions"

# Mirrors backend/models/knowledge/entity_geo_positions.py. The closed sets
# live in the model; the CHECK text is repeated here because a migration must
# not import application code.
_CK_STATUS = "placement_status IN ('placed','out_of_range','unparsed','missing')"
_CK_REASON = (
    "placement_reason IS NULL OR placement_reason IN "
    "('missing_property','non_numeric','latitude_range','longitude_range',"
    "'geometry_unparsed','geometry_empty')"
)
_CK_COORDS = (
    "(placement_status = 'placed' AND lon IS NOT NULL AND lat IS NOT NULL "
    "AND placement_reason IS NULL) OR "
    "(placement_status <> 'placed' AND lon IS NULL AND lat IS NULL)"
)


def upgrade() -> None:
    # server_default on the column itself, not only in the model: COPY-based
    # bulk writers that omit the column would otherwise hit NotNullViolation.
    op.add_column(
        "entity_type_definitions",
        sa.Column(
            "geo_binding",
            JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
    )

    op.create_table(
        _TABLE,
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", UUID(as_uuid=True), nullable=True),
        sa.Column(
            "project_id",
            UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "project_branch_id",
            UUID(as_uuid=True),
            sa.ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column(
            "entity_id",
            UUID(as_uuid=True),
            sa.ForeignKey("entities.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("binding_kind", sa.String(length=16), nullable=False),
        sa.Column("placement_status", sa.String(length=16), nullable=False),
        sa.Column("placement_reason", sa.String(length=32), nullable=True),
        sa.Column("lon", sa.Float(), nullable=True),
        sa.Column("lat", sa.Float(), nullable=True),
        sa.Column("min_lon", sa.Float(), nullable=True),
        sa.Column("min_lat", sa.Float(), nullable=True),
        sa.Column("max_lon", sa.Float(), nullable=True),
        sa.Column("max_lat", sa.Float(), nullable=True),
        sa.Column("geometry_wkt", sa.Text(), nullable=True),
        sa.Column(
            "source_property_names",
            JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.CheckConstraint(_CK_STATUS, name="ck_entity_geo_position_status"),
        sa.CheckConstraint(_CK_REASON, name="ck_entity_geo_position_reason"),
        sa.CheckConstraint(_CK_COORDS, name="ck_entity_geo_position_coords"),
    )
    op.create_index(f"ix_{_TABLE}_tenant_id", _TABLE, ["tenant_id"])
    op.create_index(f"ix_{_TABLE}_project_id", _TABLE, ["project_id"])
    op.create_index(f"ix_{_TABLE}_project_branch_id", _TABLE, ["project_branch_id"])
    # One placement per entity per scope. A Main row and a branch working copy
    # coexist because their project_branch_id values DIFFER, which needs no
    # help from the null rule. NULLS NOT DISTINCT is here for the Main rows
    # themselves: with the default (nulls distinct) two Main placements for one
    # entity would not conflict, the ON CONFLICT (entity_id, project_branch_id)
    # upsert in modules/ontology/geo/writer.py would have no arbiter to match,
    # and Main would silently accumulate duplicate placements for the same
    # facility. Kept in lockstep with the Index in
    # backend/models/knowledge/entity_geo_positions.py.
    op.create_index(
        "uq_entity_geo_positions_entity_branch",
        _TABLE,
        ["entity_id", "project_branch_id"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.create_index(
        "ix_entity_geo_positions_bbox",
        _TABLE,
        ["project_id", "tenant_id", "lat", "lon"],
        postgresql_where=sa.text("placement_status = 'placed'"),
    )
    op.create_index(
        "ix_entity_geo_positions_report",
        _TABLE,
        ["project_id", "tenant_id", "placement_status"],
        postgresql_include=["entity_id", "placement_reason"],
    )


def downgrade() -> None:
    op.drop_index("ix_entity_geo_positions_report", table_name=_TABLE)
    op.drop_index("ix_entity_geo_positions_bbox", table_name=_TABLE)
    op.drop_index("uq_entity_geo_positions_entity_branch", table_name=_TABLE)
    op.drop_index(f"ix_{_TABLE}_project_branch_id", table_name=_TABLE)
    op.drop_index(f"ix_{_TABLE}_project_id", table_name=_TABLE)
    op.drop_index(f"ix_{_TABLE}_tenant_id", table_name=_TABLE)
    op.drop_table(_TABLE)
    op.drop_column("entity_type_definitions", "geo_binding")
