"""Seeding for the geographic tests: one binding row, one placement row.

Five modules across ``tests/api`` and ``tests/unit`` put facilities on a map,
and each of them used to hand-write the whole ``EntityGeoPosition`` row.
``ck_entity_geo_position_coords`` and ``ix_entity_geo_positions_bbox`` are
load-bearing -- a placed row without a full envelope is rejected by the
database, and the envelope ordinates are what the region probe scans -- so a
column added to that table meant editing five files, and a seeder that drifted
would be seeding a shape production cannot produce.

The type registry row is seeded alongside the placement everywhere, because
every geographic read joins it: a placement whose binding is not visible to the
reader is not an entity the reader gets back. Two ways in, for the two things
the tests are pinning:

  - :func:`bind_facility_type` writes the registry row directly, which is what
    a test varying ``project_branch_id`` or clearing a binding to ``{}`` needs.
  - :func:`create_facility_type` goes through ``create_type_definition``, which
    is what a test exercising the service's own placement side effects needs.

A GEOGRAPHIC TEST MUST SEED PLACEMENT ROWS, NOT PROJECTION NODES. Writing
``geo_x``/``geo_y`` straight onto ``network_graph_projection_nodes`` with an
invented ``geo_placement_signature`` used to work, and three fixtures did it.
It stopped working when a geographic read began re-applying placement from this
sidecar, and those fixtures had their coordinates cleared out from under them
mid-test.

The reason that is a fixture bug rather than a regression is worth stating,
because the shortcut is tempting every time: a projection whose nodes carry
coordinates that no placement row explains is a state PRODUCTION CANNOT BE IN.
Placement is a derived read model. A test that seeds the derived side and not
its source is pinning a shape the system never has, and it will keep passing
until something starts deriving -- at which point it fails for a reason that
looks like the feature is broken. Seed the placement; let the pass do the
deriving.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_geo_positions import (
    PLACEMENT_STATUS_PLACED,
    EntityGeoPosition,
)
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_types.crud import create_type_definition

LAT_LON_PROPERTIES: list[dict[str, Any]] = [
    {"name": "latitude", "type": "number", "temporal": False},
    {"name": "longitude", "type": "number", "temporal": False},
]
WKT_PROPERTIES: list[dict[str, Any]] = [{"name": "footprint", "type": "string", "temporal": False}]

LAT_LON_BINDING: dict[str, Any] = {
    "kind": "lat_lon",
    "lat_property": "latitude",
    "lon_property": "longitude",
}
WKT_BINDING: dict[str, Any] = {"kind": "wkt", "geometry_property": "footprint"}

# Which properties a row was resolved from, per binding kind. Recorded on the
# placement row itself so a rename of a bound property is detectable there.
LAT_LON_SOURCE_PROPERTIES: dict[str, Any] = {"lat": "latitude", "lon": "longitude"}
WKT_SOURCE_PROPERTIES: dict[str, Any] = {"geometry": "footprint"}


def bind_facility_type(
    session: Session,
    project: Project,
    *,
    name: str = "facility",
    geo_binding: dict[str, Any] | None = None,
    properties: list[dict[str, str]] | None = None,
    project_branch_id: uuid.UUID | None = None,
) -> EntityTypeDefinition:
    """The registry row a placement row could only have come from.

    ``geo_binding=None`` means the lat/lon binding; pass ``{}`` for a type that
    declares none, which is how a branch takes a type off its own map.
    """

    binding = dict(LAT_LON_BINDING) if geo_binding is None else dict(geo_binding)
    definition = EntityTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=project_branch_id,
        name=name,
        display_name=name.replace("_", " ").title(),
        properties=list(properties if properties is not None else LAT_LON_PROPERTIES),
        geo_binding=binding,
    )
    session.add(definition)
    session.flush()
    return definition


def create_facility_type(
    session: Session,
    project: Project,
    *,
    name: str = "facility",
    geo_binding: dict[str, Any] | None = None,
    properties: list[dict[str, str]] | None = None,
) -> EntityTypeDefinition:
    """Same row, written through the service that also places entities."""

    definition = create_type_definition(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        display_name=name.replace("_", " ").title(),
        properties=list(properties if properties is not None else LAT_LON_PROPERTIES),
        geo_binding=dict(LAT_LON_BINDING) if geo_binding is None else dict(geo_binding),
    )
    session.flush()
    return definition


def facility_entity(
    session: Session,
    project: Project,
    name: str,
    *,
    entity_type: str = "facility",
    properties: dict[str, Any] | None = None,
    mention_count: int = 3,
) -> Entity:
    """A facility with no placement of its own."""

    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        mention_count=mention_count,
        properties=dict(properties or {}),
    )
    session.add(entity)
    session.flush()
    return entity


def placed_geo_position(
    project: Project,
    entity: Entity,
    *,
    lon: float,
    lat: float,
    envelope: tuple[float, float, float, float] | None = None,
    geometry_wkt: str | None = None,
    binding_kind: str = "lat_lon",
    source_property_names: dict[str, Any] | None = None,
    project_branch_id: uuid.UUID | None = None,
) -> EntityGeoPosition:
    """A ``placed`` row, envelope included.

    The envelope is not optional in the database: ``ck_entity_geo_position_coords``
    rejects a placed row missing any of the four ordinates, and the region
    probe scans them rather than the representative point. It defaults to the
    point's own degenerate box, which is exactly what a ``lat_lon`` binding
    resolves.
    """

    min_lon, min_lat, max_lon, max_lat = envelope or (lon, lat, lon, lat)
    return EntityGeoPosition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=project_branch_id,
        entity_id=entity.id,
        binding_kind=binding_kind,
        placement_status=PLACEMENT_STATUS_PLACED,
        lon=lon,
        lat=lat,
        min_lon=min_lon,
        min_lat=min_lat,
        max_lon=max_lon,
        max_lat=max_lat,
        geometry_wkt=geometry_wkt,
        source_property_names=dict(
            source_property_names
            if source_property_names is not None
            else LAT_LON_SOURCE_PROPERTIES
        ),
    )


def unplaced_geo_position(
    project: Project,
    entity: Entity,
    *,
    placement_status: str,
    placement_reason: str,
    binding_kind: str = "lat_lon",
    source_property_names: dict[str, Any] | None = None,
    project_branch_id: uuid.UUID | None = None,
) -> EntityGeoPosition:
    """A row that records WHY an entity has no position.

    Carries no coordinates at all, which the same check constraint enforces:
    there is no clamping and no ``(0, 0)`` fallback.
    """

    return EntityGeoPosition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=project_branch_id,
        entity_id=entity.id,
        binding_kind=binding_kind,
        placement_status=placement_status,
        placement_reason=placement_reason,
        source_property_names=dict(
            source_property_names
            if source_property_names is not None
            else LAT_LON_SOURCE_PROPERTIES
        ),
    )


def place_facility(
    session: Session,
    project: Project,
    name: str,
    *,
    lon: float,
    lat: float,
    envelope: tuple[float, float, float, float] | None = None,
    geometry_wkt: str | None = None,
    binding_kind: str = "lat_lon",
    source_property_names: dict[str, Any] | None = None,
    entity_type: str = "facility",
    properties: dict[str, Any] | None = None,
    project_branch_id: uuid.UUID | None = None,
) -> Entity:
    """A facility and its placement, flushed. The common case, in one call."""

    entity = facility_entity(
        session,
        project,
        name,
        entity_type=entity_type,
        properties=properties,
    )
    session.add(
        placed_geo_position(
            project,
            entity,
            lon=lon,
            lat=lat,
            envelope=envelope,
            geometry_wkt=geometry_wkt,
            binding_kind=binding_kind,
            source_property_names=source_property_names,
            project_branch_id=project_branch_id,
        )
    )
    session.flush()
    return entity


__all__ = [
    "LAT_LON_BINDING",
    "LAT_LON_PROPERTIES",
    "LAT_LON_SOURCE_PROPERTIES",
    "WKT_BINDING",
    "WKT_PROPERTIES",
    "WKT_SOURCE_PROPERTIES",
    "bind_facility_type",
    "create_facility_type",
    "facility_entity",
    "place_facility",
    "placed_geo_position",
    "unplaced_geo_position",
]


def force_worker_window_builds(monkeypatch: Any) -> None:
    """Make every window miss take the durable worker path, as a large projection does.

    Small projections pack their windows inside the request; tests of the
    queue, the 202 and the retry route pretend the projection is too big for
    that.
    """

    monkeypatch.setattr(
        "backend.api.network.graph_binary_helpers.inline_binary_work_fits",
        lambda _projection: False,
    )
