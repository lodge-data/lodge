"""Make the geographic read paths indexable at national scale.

0403 shipped ``entity_geo_positions`` with two indexes that the queries built
on top of it cannot actually use.

``ix_entity_geo_positions_bbox`` keyed ``(project_id, tenant_id, lat, lon)``,
the representative point. Region select does not filter on the point: the
region predicate is an ENVELOPE OVERLAP, because a county or corridor
footprint straddling the drawn boundary is inside the analyst's question even
when its representative point is outside. So the probe named
``min_lat``/``max_lat``/``min_lon``/``max_lon`` and the index named a pair
nothing referenced. Re-keyed onto the envelope, with ``project_branch_id`` as a
key column so the branch overlay is a searchable predicate rather than a heap
filter.

``ix_entity_geo_positions_report`` INCLUDEd only the two report columns, so the
geographic freshness signature -- ``count(*)`` plus ``max(updated_at)`` over
(project, tenant, branch), evaluated once per pan and per zoom of every
geographic pane -- had to fetch every row from the heap to read a timestamp.
``updated_at`` and ``project_branch_id`` join the INCLUDE so that aggregate is
index-only.

The CHECK is tightened in the same migration because it is what makes the new
index usable. ``resolve_entity_placement`` returns an envelope on every
``placed`` outcome (the degenerate box of the point itself for a lat_lon
binding, ``geometry.bounds`` otherwise) and clears all four ordinates on every
unplaced outcome, so this states an invariant the writer has always held. With
it stated, the region query drops the ``COALESCE(max_lat, lat)`` wrapper that
no btree can range-scan.

Revision ID: 0405
Revises: 0404
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0407"
down_revision = "0406"
branch_labels = None
depends_on = None

_TABLE = "entity_geo_positions"

_BBOX_INDEX = "ix_entity_geo_positions_bbox"
_BBOX_KEYS_OLD = ["project_id", "tenant_id", "lat", "lon"]
_BBOX_KEYS_NEW = [
    "project_id",
    "tenant_id",
    "min_lat",
    "max_lat",
    "min_lon",
    "max_lon",
    "project_branch_id",
]
_BBOX_WHERE = "placement_status = 'placed'"

_REPORT_INDEX = "ix_entity_geo_positions_report"
_REPORT_KEYS = ["project_id", "tenant_id", "placement_status"]
_REPORT_INCLUDE_OLD = ["entity_id", "placement_reason"]
_REPORT_INCLUDE_NEW = ["entity_id", "placement_reason", "project_branch_id", "updated_at"]

# Kept in lockstep with CK_PLACEMENT_COORDS in
# backend/models/knowledge/entity_geo_positions.py. Repeated as text because a
# migration must not import application code.
_COORDS_CONSTRAINT = "ck_entity_geo_position_coords"
_CK_COORDS_OLD = (
    "(placement_status = 'placed' AND lon IS NOT NULL AND lat IS NOT NULL "
    "AND placement_reason IS NULL) OR "
    "(placement_status <> 'placed' AND lon IS NULL AND lat IS NULL)"
)
_CK_COORDS_NEW = (
    "(placement_status = 'placed' AND lon IS NOT NULL AND lat IS NOT NULL "
    "AND min_lon IS NOT NULL AND min_lat IS NOT NULL "
    "AND max_lon IS NOT NULL AND max_lat IS NOT NULL "
    "AND placement_reason IS NULL) OR "
    "(placement_status <> 'placed' AND lon IS NULL AND lat IS NULL "
    "AND min_lon IS NULL AND min_lat IS NULL "
    "AND max_lon IS NULL AND max_lat IS NULL)"
)


def upgrade() -> None:
    op.drop_index(_BBOX_INDEX, table_name=_TABLE)
    op.create_index(
        _BBOX_INDEX,
        _TABLE,
        _BBOX_KEYS_NEW,
        postgresql_where=sa.text(_BBOX_WHERE),
    )

    op.drop_index(_REPORT_INDEX, table_name=_TABLE)
    op.create_index(
        _REPORT_INDEX,
        _TABLE,
        _REPORT_KEYS,
        postgresql_include=_REPORT_INCLUDE_NEW,
    )

    op.drop_constraint(_COORDS_CONSTRAINT, _TABLE, type_="check")
    op.create_check_constraint(_COORDS_CONSTRAINT, _TABLE, _CK_COORDS_NEW)


def downgrade() -> None:
    op.drop_constraint(_COORDS_CONSTRAINT, _TABLE, type_="check")
    op.create_check_constraint(_COORDS_CONSTRAINT, _TABLE, _CK_COORDS_OLD)

    op.drop_index(_REPORT_INDEX, table_name=_TABLE)
    op.create_index(
        _REPORT_INDEX,
        _TABLE,
        _REPORT_KEYS,
        postgresql_include=_REPORT_INCLUDE_OLD,
    )

    op.drop_index(_BBOX_INDEX, table_name=_TABLE)
    op.create_index(
        _BBOX_INDEX,
        _TABLE,
        _BBOX_KEYS_OLD,
        postgresql_where=sa.text(_BBOX_WHERE),
    )
