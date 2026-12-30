"""Project-scoped entity type definitions.

The canonical ontology layer for a project: entity types
(Person, Organization, Publication, Grant, etc.) are defined in
the project that owns the assets, mappings, resolution policies,
and relationship projectors that consume them.

Distinct from :class:`backend.models.knowledge.entities.OntologySchema`
(legacy per-project JSONB blob of types). This table is the
durable project-level type registry used by admin configuration,
pipeline asset contracts, and runtime ontology materialization.

Property schema (stored as JSONB list of objects):
  - ``name`` (str, required, snake_case)
  - ``type`` (str, required) — one of ``PROPERTY_TYPES``
  - ``required`` (bool, default false)
  - ``description`` (str, optional)
  - ``enum_values`` (list[str], required iff type == "enum")
  - ``temporal`` (bool, default false) -- the value changes over time, so
    writes must carry dates and land as entity time-series observations
  - ``integer`` (bool, default false; number properties only) -- values must
    be whole numbers

The shape is validated at the service layer — JSONB itself
won't enforce it. Per the Foundry parallel: object types tend
to evolve rather than churn, so a ``deprecated_at`` soft-flag
preserves historical attribution to entities that were typed
under a now-retired definition.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin
from backend.models.knowledge.geo_shape_style import GEO_SHAPE_STYLE_KEYS

# Layer: which side of the schema boundary a type belongs to. Pinned by
# a DB CHECK constraint (mirrored in ``__table_args__`` so the
# metadata-built test schema carries it too):
#   - ``world``       — real-world resolved entities (Person,
#     Organization, Parish). The resolution engine merges these.
#   - ``operational``  — process objects created by workflows and
#     never resolved (Campaign, Opportunity, Order).
STRATUM_WORLD = "world"
STRATUM_OPERATIONAL = "operational"

# A display preference; the bound keeps one from bloating every ontology read.
SUMMARY_CARD_MAX_CHARS = 16_384

STRATA: tuple[str, ...] = (
    STRATUM_WORLD,
    STRATUM_OPERATIONAL,
)

# Canonical property type values. Pinned via service-layer
# validation, not a DB CHECK — JSONB doesn't enforce nested
# structure. Tests pin the contract.
PROPERTY_TYPE_STRING = "string"
PROPERTY_TYPE_NUMBER = "number"
PROPERTY_TYPE_BOOLEAN = "boolean"
PROPERTY_TYPE_DATE = "date"
PROPERTY_TYPE_URL = "url"
PROPERTY_TYPE_ENUM = "enum"
# A geometry-valued property: WKT, or GeoJSON that normalizes to WKT. Declared
# rather than sniffed, so a geo binding of kind "wkt"/"geojson" can require the
# property it names to actually be geometry-typed. A WKT string declared
# ``string`` lands in ``value_text`` under an md5-hash index and is
# structurally unqueryable, which is why the type exists.
PROPERTY_TYPE_GEOMETRY = "geometry"
# A structured property: any JSON value (an object, an array, or a scalar)
# stored as given in the entity's JSONB properties. A route plan or a stop
# list is one value with internal structure, not text: declaring it ``string``
# refuses every write of the object the readers expect.
PROPERTY_TYPE_JSON = "json"

PROPERTY_TYPES: tuple[str, ...] = (
    PROPERTY_TYPE_STRING,
    PROPERTY_TYPE_NUMBER,
    PROPERTY_TYPE_BOOLEAN,
    PROPERTY_TYPE_DATE,
    PROPERTY_TYPE_URL,
    PROPERTY_TYPE_ENUM,
    PROPERTY_TYPE_GEOMETRY,
    PROPERTY_TYPE_JSON,
)

# Types a property cannot be dated in: dated observations hold number, string,
# boolean or datetime values. Such a property is never asked to decide
# ``temporal``, and ``temporal: true`` on one is refused.
UNDATED_PROPERTY_TYPES: frozenset[str] = frozenset({PROPERTY_TYPE_GEOMETRY, PROPERTY_TYPE_JSON})

# ``temporal: true`` on a property definition: the property is time-varying.
# Entity writes refuse a flat value for it and accept only dated values
# ({"value", "valid_from", "valid_to"?}), which are stored as entity
# time-series observations rather than overwriting one scalar. Geometry
# properties cannot be temporal: observations hold number, string, boolean
# or datetime values.
PROPERTY_TEMPORAL = "temporal"
#: How a writer decides ``temporal`` for a property, quoted by every refusal that asks.
TEMPORAL_DECISION_ADVICE = (
    "'temporal' on each new property by asking: can this value differ for the same record "
    "on two different dates? If it can, 'temporal': true, and its values are written dated "
    "(when each began, and ended if it did). If it cannot, 'temporal': false."
)
# ``integer: true`` on a ``number`` property: values must be whole numbers.
# A constraint on the number type, not a separate type.
PROPERTY_INTEGER = "integer"

# How an entity of this type gets a position on a map. Declared on the type,
# resolved into ``entity_geo_positions``, never sniffed from property names at
# query time. ``{}`` means unbound: the type does not appear on the map.
GEO_BINDING_KIND_LAT_LON = "lat_lon"
GEO_BINDING_KIND_WKT = "wkt"
GEO_BINDING_KIND_GEOJSON = "geojson"

GEO_BINDING_KINDS: tuple[str, ...] = (
    GEO_BINDING_KIND_LAT_LON,
    GEO_BINDING_KIND_WKT,
    GEO_BINDING_KIND_GEOJSON,
)

# The only spatial reference the placement pipeline speaks. A binding may state
# it explicitly; any other value is rejected rather than silently assumed, so a
# state-plane coordinate set never lands on the map a thousand kilometres off.
GEO_BINDING_SRID = 4326

# Closed key sets per kind, used by validation to reject a typo'd key (a
# misspelled ``lat_column`` must fail loudly, not silently unbind the type).
GEO_BINDING_KEYS: dict[str, frozenset[str]] = {
    GEO_BINDING_KIND_LAT_LON: frozenset(
        {"kind", "lat_property", "lon_property", "srid", "render_as", "temporal"}
    ),
    GEO_BINDING_KIND_WKT: frozenset(
        {"kind", "geometry_property", "srid", "draw_shape", "draw_order", "render_as"}
        | GEO_SHAPE_STYLE_KEYS
    ),
    GEO_BINDING_KIND_GEOJSON: frozenset(
        {"kind", "geometry_property", "srid", "draw_shape", "draw_order", "render_as"}
        | GEO_SHAPE_STYLE_KEYS
    ),
}

# ``draw_shape`` (geometry kinds only): whether the map paints the shape
# itself as a zone. On by default, because a type bound to a polygon almost
# always means the polygon; off for a type whose geometry is a footprint the
# map already shows another way. Absent means on.
GEO_BINDING_DRAW_SHAPE = "draw_shape"

# ``temporal`` (lat_lon only): positions are dated location observations of
# the two coordinate properties, not one flat pair that each write overwrites.
# Entity writes then require dated coordinates, and the type keeps a location
# history exactly as a ``geo_track_binding`` over the same two properties does
# (that binding is derived when the type declares none). Geometry kinds cannot
# be temporal: observations hold scalar values, not shapes.
GEO_BINDING_TEMPORAL = "temporal"

# ``draw_order`` (geometry kinds only): WHERE IN THE STACK this type's shapes
# are painted. Higher draws later, so higher is nearer the viewer. Absent means
# 0, and types that all leave it absent keep the default ordering, which paints
# the largest shape first so a small shape is never buried under a continent.
#
# It exists because stacking is an ONTOLOGY question, not a rendering detail. A
# deployment that colours countries by a score and also draws weather warnings
# over them has to say which one it wants to read, and the answer differs by
# deployment. Encoding it in the client would make the map's meaning a property
# of the frontend build.
GEO_BINDING_DRAW_ORDER = "draw_order"

#: Bound so a declaration stays a stacking hint rather than a way to express a
#: z-index nobody can reason about.
GEO_BINDING_DRAW_ORDER_RANGE = (-1000, 1000)

# ``render_as`` (every kind): HOW MANY MARKS this type's entities are worth
# at a glance. ``point`` draws each entity; ``cluster`` groups nearby
# ones into a counted bubble. Absent means ``point``.
#
# Same argument as ``draw_order`` one field up: this is an ontology question,
# not a rendering detail. Whether a type reads better as individuals or as
# density is a property of what the type IS -- 16,000 news items are a heat of
# coverage, 28 route chokepoints are twenty-eight specific places -- and it
# does not change because a different pane is looking. Leaving it to the
# client made it a property of the frontend build, and made a map showing
# hazards over infrastructure impossible to state: one pane-wide mode had to
# be right for every layer at once.
#
# Geometry kinds have exactly the same say. A type bound to a geometry still
# gets ONE MARK per entity -- at the point itself for a Point, at the centroid
# for a shape -- and that mark is what clusters or does not. ``draw_shape``
# decides whether the shape is painted; this decides how the marks read. The
# two are independent: 2,800 infrastructure assets bound to GeoJSON points are
# density at world zoom whatever kind their binding names, and refusing the
# declaration on kind alone left the busiest layers in a deployment unable to
# say so.
GEO_BINDING_RENDER_AS = "render_as"
GEO_BINDING_RENDER_AS_POINT = "point"
GEO_BINDING_RENDER_AS_CLUSTER = "cluster"
GEO_BINDING_RENDER_AS_VALUES: tuple[str, ...] = (
    GEO_BINDING_RENDER_AS_POINT,
    GEO_BINDING_RENDER_AS_CLUSTER,
)

# How an entity of this type MOVES. Separate from ``geo_binding``, which
# declares one current position: a truck's placement is a single point that gets
# overwritten, while its route is a timeline. The two are declared separately
# because a type can have either, both, or neither, and because they resolve
# through different machinery -- placement through ``entity_geo_positions``,
# motion through the entity's time-series property refs, which already point at
# the telematics/AIS/GPS DataTable the export landed in.
#
# The named properties must be TIME-SERIES properties: the binding does not read
# a scalar lat/lon off the entity, it reads the backing table those two
# properties were materialized from.
GEO_TRACK_BINDING_KIND_LAT_LON_SERIES = "lat_lon_series"

# WHEN an entity of this type is valid: the two date properties that open and
# close its window. Either side may be absent (unbounded). Denormalised onto
# ``entities.valid_from`` / ``valid_to`` at property sync so the packed graph,
# the map replay clock and as-of reads never parse property bags. ``{}`` means
# timeless.
TIME_BINDING_VALID_FROM = "valid_from_property"
TIME_BINDING_VALID_TO = "valid_to_property"
TIME_BINDING_KEYS: frozenset[str] = frozenset({TIME_BINDING_VALID_FROM, TIME_BINDING_VALID_TO})
#: What a bound property may be declared. ``date`` says what it is; ``string``
#: is what an ingested ISO timestamp actually lands as, and nothing coerces
#: either, so the parse is the real gate.
TIME_BINDING_PROPERTY_TYPES: tuple[str, ...] = (PROPERTY_TYPE_DATE, PROPERTY_TYPE_STRING)

GEO_TRACK_BINDING_KINDS: tuple[str, ...] = (GEO_TRACK_BINDING_KIND_LAT_LON_SERIES,)

# Where a drawn path came from. This is the honesty axis of the whole feature,
# and it is a closed set on purpose -- a viewer must always be able to tell what
# the line in front of them is a claim about.
#
#   observed -- the breadcrumbs themselves, connected in order. A 30-second feed
#     already traces the road, because the road is where the asset was. A
#     15-minute feed cuts a straight segment across a lake, and that segment is
#     an honest depiction of ignorance rather than a claim about the route.
#   supplied -- real path geometry that ARRIVED WITH THE SOURCE. Most TMS and
#     telematics exports carry a road polyline per leg. Drawing it is honest
#     because the geometry is the source's, not ours.
#   planned -- a scheduled trajectory projected from an approved route whose
#     geometry came from the configured road provider. It is neither telemetry
#     nor source-supplied history and must remain visually distinct from both.
#
# A third class -- INFERRED, a sparse ping sequence snapped to a road network by
# a routing engine -- is deliberately absent, because nothing in this repo
# produces one. This tuple is the seam where it would land; see
# ``modules/ontology/timeseries/track`` for what adding it touches. It must
# never be folded into either of the two above, for the same reason the
# generated square facility footprint was deleted: a shape that looks
# authoritative and was invented is worse than no shape at all.
GEO_TRACK_PROVENANCE_OBSERVED = "observed"
GEO_TRACK_PROVENANCE_SUPPLIED = "supplied"
GEO_TRACK_PROVENANCE_PLANNED = "planned"

GEO_TRACK_PROVENANCES: tuple[str, ...] = (
    GEO_TRACK_PROVENANCE_OBSERVED,
    GEO_TRACK_PROVENANCE_SUPPLIED,
    GEO_TRACK_PROVENANCE_PLANNED,
)

# Closed key set per kind, same discipline as GEO_BINDING_KEYS: a typo'd key
# must fail loudly rather than silently leave the type motionless.
#
# ``path_property`` is OPTIONAL and names a geometry-typed property whose cells
# hold the path actually travelled to reach that observation, one LINESTRING per
# row. Present, the reader returns that geometry and labels it ``supplied``;
# absent, the caller has the pings and nothing else, which is ``observed``.
GEO_TRACK_BINDING_KEYS: dict[str, frozenset[str]] = {
    GEO_TRACK_BINDING_KIND_LAT_LON_SERIES: frozenset(
        {"kind", "lat_property", "lon_property", "path_property", "srid"}
    ),
}


class EntityTypeDefinition(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """One canonical entity type in a project's ontology registry."""

    __tablename__ = "entity_type_definitions"
    __table_args__ = (
        Index(
            "uq_entity_type_def_project_name",
            "tenant_id",
            "project_id",
            "name",
            "project_branch_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_entity_type_def_project",
            "tenant_id",
            "project_id",
        ),
        CheckConstraint(
            "stratum IN ('world','operational')",
            name="ck_entity_type_def_stratum",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    name: str = Field(max_length=64)
    display_name: str = Field(max_length=128)
    stratum: str = Field(
        default=STRATUM_WORLD,
        sa_column=Column(
            String(16),
            nullable=False,
            server_default=STRATUM_WORLD,
        ),
        description=(
            "Which schema layer this type belongs to: 'world' for resolved "
            "real-world entities, or 'operational' for process objects that "
            "are never resolved. Constrained by the ck_entity_type_def_stratum CHECK."
        ),
    )
    parent_type: Optional[str] = Field(
        default=None,
        sa_column=Column(String(64), nullable=True),
        description=(
            "Name (string ref, not FK) of another entity type in the same "
            "project that is this type's DAG parent (subtype_of). Mirrors the "
            "from_entity_type/to_entity_type string-ref convention. The "
            "parent must share this type's stratum and the parent chain must "
            "not cycle."
        ),
    )
    description: Optional[str] = Field(
        default=None,
        sa_column=Column(Text, nullable=True),
    )
    properties: list[dict[str, Any]] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    operational_config: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
        description=(
            "Optional operating-graph capability for this object type. "
            "Validated by service code; expected v1 shape is "
            "{'enabled': bool, 'state_property': str | null}."
        ),
    )
    geo_binding: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
        description=(
            "How entities of this type get a position on a map. ``{}`` means "
            "unbound. Otherwise a closed shape keyed by ``kind``: "
            "{'kind':'lat_lon','lat_property':str,'lon_property':str} or "
            "{'kind':'wkt'|'geojson','geometry_property':str}, each with an "
            "optional ``srid`` that must be 4326. A lat_lon binding may set "
            "``temporal: true`` to keep positions as dated observations. Validated by "
            "``entity_types.validation.validate_geo_binding`` against this "
            "type's own declared properties, so a binding can never name a "
            "property the type does not have."
        ),
    )
    time_binding: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
        description=(
            "When entities of this type are valid. ``{}`` means timeless. "
            "Otherwise {'valid_from_property': str, 'valid_to_property': str}, "
            "either key optional, each naming one of this type's ``date`` or "
            "``string`` properties holding ISO 8601 values. Validated by "
            "``entity_types.validation.validate_time_binding``; "
            "the window lands on ``entities.valid_from`` / ``valid_to``."
        ),
    )
    geo_track_binding: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
        description=(
            "How entities of this type MOVE. ``{}`` means the type does not "
            "move. Otherwise "
            "{'kind':'lat_lon_series','lat_property':str,'lon_property':str} "
            "with an optional ``srid`` that must be 4326, where the two named "
            "properties are TIME-SERIES properties backed either by a DataTable "
            "or by native attributed entity observations. The binding names "
            "logical properties rather than their storage backend. Validated by "
            "``entity_types.validation.validate_geo_track_binding`` against "
            "this type's own declared properties. The server_default lives on "
            "the DB column too, not only here: COPY-based writers omit columns "
            "they do not list, and a NOT NULL column defaulted only in the ORM "
            "fails the COPY."
        ),
    )
    type_aliases: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
        description=(
            "Operator-curated raw-type surfaces that canonicalize to this "
            "definition's name at ingest/projection, e.g. ['team', "
            "'football_team'] on sports_team. Mirrors predicate_aliases."
        ),
    )
    summary_card: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
        description=(
            "What the node summary card shows for entities of this type. "
            "``{}`` means the built-in curated card. Otherwise the same shape "
            "the network pane parses (``nodeSummaryCard.ts``): title_property, "
            "fields (ordered property names; absent means the curated facts, "
            "[] means no property rows), image (true for attached media "
            "or {'property': name} for an image-URL property), stats (false "
            "hides the counts row), links ([{label, href?, action?}]). Kept "
            "deliberately tolerant at this layer — unknown keys are dropped by "
            "the client parser — because the card is display preference, not "
            "an integrity contract. The server_default lives on the DB column "
            "too, not only here: COPY-based writers omit columns they do not "
            "list, and a NOT NULL column defaulted only in the ORM fails the "
            "COPY."
        ),
    )
    icon: Optional[str] = Field(default=None, max_length=64)
    color: Optional[str] = Field(default=None, max_length=7)
    avatar_property: Optional[str] = Field(
        default=None,
        max_length=128,
        description=(
            "Name of a property on this type whose value is an image URL, used "
            "as each entity's avatar when none was uploaded. One binding gives "
            "every entity of the type a picture without anyone uploading "
            "anything -- schools with a crest URL, people with a headshot. The "
            "image is fetched and cached on first view rather than handed to "
            "the browser, so a viewer's address never reaches the image host."
        ),
    )
    deprecated_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    created_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )


__all__ = [
    "GEO_BINDING_KEYS",
    "GEO_BINDING_DRAW_ORDER",
    "GEO_BINDING_DRAW_ORDER_RANGE",
    "GEO_BINDING_KINDS",
    "GEO_BINDING_KIND_GEOJSON",
    "GEO_BINDING_KIND_LAT_LON",
    "GEO_BINDING_KIND_WKT",
    "GEO_BINDING_SRID",
    "GEO_TRACK_BINDING_KEYS",
    "GEO_TRACK_BINDING_KINDS",
    "GEO_TRACK_BINDING_KIND_LAT_LON_SERIES",
    "GEO_TRACK_PROVENANCES",
    "GEO_TRACK_PROVENANCE_OBSERVED",
    "GEO_TRACK_PROVENANCE_PLANNED",
    "GEO_TRACK_PROVENANCE_SUPPLIED",
    "PROPERTY_TYPES",
    "UNDATED_PROPERTY_TYPES",
    "PROPERTY_TYPE_BOOLEAN",
    "PROPERTY_TYPE_DATE",
    "PROPERTY_TYPE_ENUM",
    "PROPERTY_TYPE_GEOMETRY",
    "PROPERTY_TYPE_JSON",
    "PROPERTY_TYPE_NUMBER",
    "PROPERTY_TYPE_STRING",
    "PROPERTY_TYPE_URL",
    "STRATA",
    "STRATUM_OPERATIONAL",
    "STRATUM_WORLD",
    "EntityTypeDefinition",
]
