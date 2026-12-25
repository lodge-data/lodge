"""Where each entity sits on the earth, resolved from its type's geo binding.

A DERIVED SIDECAR of ``entities.properties``, the same shape as
``ontology_property_values``: one row per (entity, branch), rebuildable at any
time from ``entity_type_definitions.geo_binding`` plus the entity's own
properties. Placement is resolved once on write and read back as coordinates,
never sniffed from property names at query time.

Why a sidecar rather than columns on ``entities``: the binding is declared on
the TYPE, so placement is recomputed whenever a binding changes without
touching the entity display model, and an unplaceable entity keeps a row
recording *why* it could not be placed instead of silently vanishing from the
map. ``placement_status`` plus ``placement_reason`` is that record; the
per-type placement report reads exactly this table.

Non-``placed`` rows carry no coordinates at all. There is no clamping and no
``(0, 0)`` fallback: a null-island cluster on a facilities map is a
correctness bug, not a cosmetic one.

No PostGIS type and no GiST index. Migration 0177 catches ``NotSupportedError``
when creating the extension and continues, so PostGIS may legitimately be
absent; a required PostGIS read path would make the map undeployable on stock
Postgres. The envelope ordinates plus a btree on ``(lat, lon)`` serve the
bounding-box candidate query, and exact polygon refinement runs in Python with
shapely over ``geometry_wkt`` for an already-capped candidate set.

The entity's type is deliberately NOT denormalized here. Reclassifying an
entity out of a geo-bound type would leave a stale copy behind, and the report
already joins ``entities`` to filter archived rows, so the join buys
correctness for free.
"""

from __future__ import annotations

import uuid
from typing import Any, Optional

from sqlalchemy import CheckConstraint, Column, Float, ForeignKey, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, Index, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin

# Placement outcome. Closed set, pinned by a DB CHECK.
#   - ``placed``       coordinates are real and inside valid ranges.
#   - ``out_of_range`` a coordinate parsed but fell outside [-90,90]/[-180,180].
#   - ``unparsed``     the property was present but could not be read as a
#                      coordinate or coerced to geometry.
#   - ``missing``      the bound property is absent from the entity entirely.
PLACEMENT_STATUS_PLACED = "placed"
PLACEMENT_STATUS_OUT_OF_RANGE = "out_of_range"
PLACEMENT_STATUS_UNPARSED = "unparsed"
PLACEMENT_STATUS_MISSING = "missing"

PLACEMENT_STATUSES: tuple[str, ...] = (
    PLACEMENT_STATUS_PLACED,
    PLACEMENT_STATUS_OUT_OF_RANGE,
    PLACEMENT_STATUS_UNPARSED,
    PLACEMENT_STATUS_MISSING,
)

# Why a non-``placed`` row could not be placed. NULL iff ``placed``. Closed
# set, pinned by a DB CHECK, so the placement report can name the fix rather
# than reporting an undifferentiated "unplaceable" count.
#   - ``missing_property``    a property named by the binding is absent.
#   - ``non_numeric``         a lat/lon value is not a strict float. Strict on
#                             purpose: "43.07, -89.40" must not yield 43.07.
#   - ``latitude_range``      latitude outside [-90, 90].
#   - ``longitude_range``     longitude outside [-180, 180].
#   - ``geometry_unparsed``   the value is not WKT or GeoJSON that shapely reads.
#   - ``geometry_empty``      the geometry parsed but is empty, so it has no
#                             representative point and no envelope.
PLACEMENT_REASON_MISSING_PROPERTY = "missing_property"
PLACEMENT_REASON_NON_NUMERIC = "non_numeric"
PLACEMENT_REASON_LATITUDE_RANGE = "latitude_range"
PLACEMENT_REASON_LONGITUDE_RANGE = "longitude_range"
PLACEMENT_REASON_GEOMETRY_UNPARSED = "geometry_unparsed"
PLACEMENT_REASON_GEOMETRY_EMPTY = "geometry_empty"
# The type places from location history and this entity has none yet.
PLACEMENT_REASON_NO_LOCATION_HISTORY = "no_location_history"

PLACEMENT_REASONS: tuple[str, ...] = (
    PLACEMENT_REASON_MISSING_PROPERTY,
    PLACEMENT_REASON_NON_NUMERIC,
    PLACEMENT_REASON_LATITUDE_RANGE,
    PLACEMENT_REASON_LONGITUDE_RANGE,
    PLACEMENT_REASON_GEOMETRY_UNPARSED,
    PLACEMENT_REASON_GEOMETRY_EMPTY,
    PLACEMENT_REASON_NO_LOCATION_HISTORY,
)


def _quoted(values: tuple[str, ...]) -> str:
    return ",".join(f"'{value}'" for value in values)


CK_PLACEMENT_STATUS = f"placement_status IN ({_quoted(PLACEMENT_STATUSES)})"
CK_PLACEMENT_REASON = (
    f"placement_reason IS NULL OR placement_reason IN ({_quoted(PLACEMENT_REASONS)})"
)
# A placed row has a representative point AND a full envelope and no reason; an
# unplaced row has neither. Enforced in the database because every consumer of
# this table reads `lon`/`lat` behind `placement_status = 'placed'` and would
# otherwise have to defend against a half-written row.
#
# The envelope half is what makes the bounding-box probe indexable.
# `resolve_entity_placement` returns an envelope on every `placed` outcome (the
# point's own degenerate box for a lat_lon binding, the geometry's bounds
# otherwise), so the region query can compare `min_lat`/`max_lat`/`min_lon`/
# `max_lon` DIRECTLY. A `COALESCE(max_lat, lat)` would be an expression no
# btree can range-scan, which turned every drawn region into a full scan of the
# project's placements.
CK_PLACEMENT_COORDS = (
    "(placement_status = 'placed' AND lon IS NOT NULL AND lat IS NOT NULL "
    "AND min_lon IS NOT NULL AND min_lat IS NOT NULL "
    "AND max_lon IS NOT NULL AND max_lat IS NOT NULL "
    "AND placement_reason IS NULL) OR "
    "(placement_status <> 'placed' AND lon IS NULL AND lat IS NULL "
    "AND min_lon IS NULL AND min_lat IS NULL "
    "AND max_lon IS NULL AND max_lat IS NULL)"
)


class EntityGeoPosition(
    UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True
):
    """One entity's resolved placement, or the reason it has none."""

    __tablename__ = "entity_geo_positions"
    __table_args__ = (
        # One placement per entity per scope. A Main row and a branch working
        # copy of the same entity coexist because their project_branch_id
        # values differ; the null rule has nothing to do with that. NULLS NOT
        # DISTINCT is what makes the MAIN rows a singleton: under the default
        # (nulls distinct) two Main placements for one entity would not
        # conflict, so the upsert in modules/ontology/geo/writer.py would find
        # no arbiter and duplicate the facility instead of correcting it. This
        # is the shape 0393 got wrong on a provenance table, and it is correct
        # here for the same reason it is correct on ontology_property_values:
        # the row IS the singleton for its scope, so duplicates are the bug.
        Index(
            "uq_entity_geo_positions_entity_branch",
            "entity_id",
            "project_branch_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        # The bounding-box candidate probe behind region select. Keyed on the
        # ENVELOPE ordinates, not the representative point, because the region
        # predicate is an envelope OVERLAP: a county footprint straddling the
        # drawn boundary is inside the question even though its representative
        # point is not. Keying `(lat, lon)` indexed a pair the query never
        # names.
        #
        # A btree can only bound the scan on the first inequality (`min_lat`),
        # but Postgres still evaluates the remaining key columns as index
        # conditions, so a row outside the box is discarded from the index
        # tuple and never costs a heap fetch. That is the whole win: at a
        # million placements the heap reads drop from every placed row in the
        # project to the rows the box actually holds.
        #
        # `project_branch_id` is a key column rather than an INCLUDE for the
        # same reason -- the branch overlay is a predicate, and an INCLUDE
        # column cannot be searched.
        #
        # Partial, because unplaced rows are the majority in a half-mapped
        # project and never satisfy a spatial predicate.
        Index(
            "ix_entity_geo_positions_bbox",
            "project_id",
            "tenant_id",
            "min_lat",
            "max_lat",
            "min_lon",
            "max_lon",
            "project_branch_id",
            postgresql_where=text("placement_status = 'placed'"),
        ),
        # Two readers share this one. The per-type placement report is an
        # aggregate over statuses that joins entities for the type name; the
        # geographic freshness signature is a `count(*)` plus
        # `max(updated_at)` over the same (project, tenant, branch) range, and
        # it runs once per pan and per zoom of every geographic pane.
        #
        # `updated_at` and `project_branch_id` are INCLUDEd so that aggregate
        # is INDEX-ONLY. Without them every row in the range needs a heap
        # fetch to read a timestamp, which is a million random reads per map
        # request on a national-scale project.
        Index(
            "ix_entity_geo_positions_report",
            "project_id",
            "tenant_id",
            "placement_status",
            postgresql_include=[
                "entity_id",
                "placement_reason",
                "project_branch_id",
                "updated_at",
            ],
        ),
        CheckConstraint(CK_PLACEMENT_STATUS, name="ck_entity_geo_position_status"),
        CheckConstraint(CK_PLACEMENT_REASON, name="ck_entity_geo_position_reason"),
        CheckConstraint(CK_PLACEMENT_COORDS, name="ck_entity_geo_position_coords"),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    entity_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("entities.id", ondelete="CASCADE"),
            nullable=False,
        )
    )
    # One of entity_type_definitions.GEO_BINDING_KINDS: which binding produced
    # this row. Recorded so a binding change can be detected per row rather
    # than only through the type definition.
    binding_kind: str = Field(sa_column=Column(String(length=16), nullable=False))
    placement_status: str = Field(sa_column=Column(String(length=16), nullable=False))
    placement_reason: Optional[str] = Field(
        default=None,
        sa_column=Column(String(length=32), nullable=True),
    )
    # Representative point. For a geometry binding this is shapely's
    # representative_point(), which is guaranteed inside the shape -- unlike a
    # centroid, which for a crescent-shaped county lands outside it.
    lon: Optional[float] = Field(default=None, sa_column=Column(Float, nullable=True))
    lat: Optional[float] = Field(default=None, sa_column=Column(Float, nullable=True))
    # Envelope. Equal to the representative point on a lat_lon binding.
    min_lon: Optional[float] = Field(default=None, sa_column=Column(Float, nullable=True))
    min_lat: Optional[float] = Field(default=None, sa_column=Column(Float, nullable=True))
    max_lon: Optional[float] = Field(default=None, sa_column=Column(Float, nullable=True))
    max_lat: Optional[float] = Field(default=None, sa_column=Column(Float, nullable=True))
    # Canonical WKT at full precision for wkt/geojson bindings, used by the
    # exact polygon refine. NULL for lat_lon and for every unplaced row.
    geometry_wkt: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    # Height of the GROUND under the representative point, in metres above sea
    # level, sampled from the deployment's configured terrain source at that
    # source's declared zoom.
    #
    # THE DATUM IS ORTHOMETRIC -- height above SEA LEVEL, not above the
    # ellipsoid. Both encodings this proxy reads publish orthometric height and
    # nothing here converts, so a client that assumed ellipsoidal would be
    # roughly 30 m out across North America: smoothly, plausibly, and with
    # nothing on screen to say so. A fact about the world: nothing about a camera, a
    # viewport or a client's tile cache may change it, which is why it is stored
    # beside the coordinates rather than asked of the browser per mark.
    #
    # NULLABLE, AND NULL IS NOT ZERO. Zero is a real elevation -- most of the
    # Netherlands sits within a metre of it -- so an unknown written as 0 would
    # draw a Colorado facility 1,700 m underground with nothing to say the
    # number was never known. NULL means exactly that: no terrain source
    # configured, no coverage at the point, or a source that could not be
    # reached. Readers must carry the distinction rather than coalescing it.
    ground_elevation_m: Optional[float] = Field(
        default=None, sa_column=Column(Float, nullable=True)
    )
    # Which properties this row was resolved from, e.g.
    # {"lat": "latitude", "lon": "longitude"} or {"geometry": "footprint"}.
    # Recorded so a rename of a bound property is detectable on the row itself.
    source_property_names: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )


__all__ = [
    "CK_PLACEMENT_COORDS",
    "CK_PLACEMENT_REASON",
    "CK_PLACEMENT_STATUS",
    "PLACEMENT_REASONS",
    "PLACEMENT_REASON_GEOMETRY_EMPTY",
    "PLACEMENT_REASON_GEOMETRY_UNPARSED",
    "PLACEMENT_REASON_LATITUDE_RANGE",
    "PLACEMENT_REASON_LONGITUDE_RANGE",
    "PLACEMENT_REASON_MISSING_PROPERTY",
    "PLACEMENT_REASON_NON_NUMERIC",
    "PLACEMENT_STATUSES",
    "PLACEMENT_STATUS_MISSING",
    "PLACEMENT_STATUS_OUT_OF_RANGE",
    "PLACEMENT_STATUS_PLACED",
    "PLACEMENT_STATUS_UNPARSED",
    "EntityGeoPosition",
]
