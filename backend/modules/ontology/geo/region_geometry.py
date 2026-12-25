"""Give a type's entities the boundary polygons the regions map already has.

A project that models countries or states usually has them as entities
with a name and no shape. The API bundles Natural Earth polygons for the
regions map mode (see ``backend/data/geo/README.md``); this copies each
polygon onto the entity that stands for it, so the entity draws as a zone,
contains the things inside it, and keys the choropleth by its own geometry
rather than by name. The type gains a geometry property and a geojson
binding when it has neither.

Matching is by normalised name (accents folded, case and punctuation
ignored) against the feature's ``name``, or by a property holding the
feature's code (ISO3 for countries, ``ARG-1309``-style ids for states). A
name that matches nothing is reported, never guessed; a name that matches
two entities is reported as ambiguous and left alone.
"""

from __future__ import annotations

import json
import re
import unicodedata
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    GEO_BINDING_KIND_GEOJSON,
    GEO_BINDING_KIND_LAT_LON,
    PROPERTY_TYPE_GEOMETRY,
    EntityTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.asset_graph.assets.network_graph_projection import (
    enqueue_network_projection_recompute,
)
from backend.modules.ontology.entity_profiles.hand_edits import owned_property_names
from backend.modules.ontology.entity_profiles.ownership import apply_action_writeback
from backend.modules.ontology.entity_types.crud import (
    get_type_definition_by_name,
    update_type_definition,
)
from backend.modules.ontology.geo.bindings import geo_binding_from_config, invalidate_geo_bindings
from backend.modules.ontology.operations.object_state import ensure_branch_entity
from backend.modules.ontology.property_values.service import (
    ensure_property_definitions,
    property_definitions_for_project,
    sync_entity_property_values,
)
from backend.modules.ontology.source_writeback.scope import note_source_edit, source_writeback_scope

#: The boundary sets the regions map mode fills; the API serves the same files.
REGION_BOUNDARY_FILES: dict[str, str] = {
    "country": "ne-50m-countries.json",
    "state": "ne-10m-states.json",
}
REGION_BOUNDARY_DIR = Path(__file__).resolve().parents[3] / "data" / "geo"

#: The walk is in Python and one transaction, like a property rename; above
#: this an operator should split the type or match a narrower one.
ENTITY_CAP = 10_000

MATCH_BY_NAME = "name"
MATCH_BY_CODE = "code"
DEFAULT_GEOMETRY_PROPERTY = "geometry"

_NON_WORD = re.compile(r"[^a-z0-9]+")


class RegionGeometryError(ValueError):
    """A request this attachment cannot act on."""


def normalize_region_name(value: Any) -> str:
    """Fold accents, case, and punctuation, the way the pane keys regions to
    entities by name (``normalizeRegionName`` in ``geoRegions.ts``)."""

    text = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode()
    return _NON_WORD.sub(" ", text.lower()).strip()


@dataclass
class RegionGeometryReport:
    kind: str
    entity_type: str
    match_by: str
    regions: int = 0
    matched: int = 0
    updated: int = 0
    #: Matched entities whose hand-edited shape was left as it is.
    hand_edits_kept: int = 0
    unmatched_regions: list[str] = field(default_factory=list)
    ambiguous_regions: list[str] = field(default_factory=list)
    entities_without_region: int = 0
    binding_declared: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "entity_type": self.entity_type,
            "match_by": self.match_by,
            "regions": self.regions,
            "matched": self.matched,
            "updated": self.updated,
            "hand_edits_kept": self.hand_edits_kept,
            "unmatched_regions": self.unmatched_regions,
            "ambiguous_regions": self.ambiguous_regions,
            "entities_without_region": self.entities_without_region,
            "binding_declared": self.binding_declared,
        }


def load_region_features(kind: str) -> list[dict[str, Any]]:
    filename = REGION_BOUNDARY_FILES.get(kind)
    if filename is None:
        raise RegionGeometryError(f"unknown region boundary set {kind!r}")
    with (REGION_BOUNDARY_DIR / filename).open("rb") as handle:
        payload = json.load(handle)
    features = payload.get("features") if isinstance(payload, dict) else None
    return [feature for feature in (features or []) if isinstance(feature, dict)]


def match_entities_to_regions(
    entities: list[tuple[uuid.UUID, str, list[str], dict[str, Any]]],
    features: list[dict[str, Any]],
    *,
    match_by: str,
    code_property: Optional[str],
) -> tuple[dict[uuid.UUID, dict[str, Any]], list[str], list[str]]:
    """Entity id -> feature, plus the region names nothing matched and the
    ones more than one entity matched.

    ``entities`` are ``(id, canonical_name, aliases, properties)``. By name,
    an entity answers to its canonical name and its aliases; by code, to
    ``properties[code_property]`` (case-insensitive). The feature's own
    ``id`` is also accepted as a name, so a country stored as ``USA`` keys.
    """

    keys: dict[str, list[uuid.UUID]] = {}

    def add(key: str, entity_id: uuid.UUID) -> None:
        if not key:
            return
        bucket = keys.setdefault(key, [])
        if entity_id not in bucket:
            bucket.append(entity_id)

    for entity_id, canonical_name, aliases, properties in entities:
        if match_by == MATCH_BY_CODE:
            raw = properties.get(code_property or "")
            if isinstance(raw, str):
                add(raw.strip().upper(), entity_id)
        else:
            add(normalize_region_name(canonical_name), entity_id)
            for alias in aliases:
                add(normalize_region_name(alias), entity_id)
    by_entity: dict[uuid.UUID, dict[str, Any]] = {}
    unmatched: list[str] = []
    ambiguous: list[str] = []
    for feature in features:
        properties = feature.get("properties") or {}
        code = str(properties.get("id") or "").strip().upper()
        name = str(properties.get("name") or "")
        if match_by == MATCH_BY_CODE:
            candidates = keys.get(code, [])
        else:
            candidates = keys.get(normalize_region_name(name), []) or keys.get(
                normalize_region_name(code), []
            )
        label = name or code
        if not candidates:
            unmatched.append(label)
            continue
        if len(candidates) > 1:
            ambiguous.append(label)
            continue
        entity_id = candidates[0]
        if entity_id in by_entity:
            # Two regions for one entity (a name shared across the set);
            # the first wins and the second is reported rather than
            # silently overwriting the polygon.
            ambiguous.append(label)
            continue
        by_entity[entity_id] = feature
    return by_entity, unmatched, ambiguous


def _declare_geometry(
    session: Session,
    *,
    project: Project,
    definition: EntityTypeDefinition,
    geometry_property: str,
) -> bool:
    """Make sure the type declares the geometry property and a geojson
    binding on it. Returns whether anything changed."""

    properties = [dict(entry) for entry in (definition.properties or []) if isinstance(entry, dict)]
    declared = next((p for p in properties if p.get("name") == geometry_property), None)
    changed = False
    if declared is None:
        properties.append({"name": geometry_property, "type": PROPERTY_TYPE_GEOMETRY})
        changed = True
    elif declared.get("type") != PROPERTY_TYPE_GEOMETRY:
        raise RegionGeometryError(
            f"property {geometry_property!r} on {definition.name!r} is declared "
            f"{declared.get('type')!r}, not {PROPERTY_TYPE_GEOMETRY!r}"
        )
    binding = geo_binding_from_config(definition.geo_binding)
    next_binding: Optional[dict[str, Any]] = None
    if binding is None or binding.kind == GEO_BINDING_KIND_LAT_LON:
        # A point binding is a centroid stand-in; the polygon supersedes it
        # and placement derives the point from the shape from here on.
        next_binding = {"kind": GEO_BINDING_KIND_GEOJSON, "geometry_property": geometry_property}
        changed = True
    elif binding.geometry_property != geometry_property:
        raise RegionGeometryError(
            f"{definition.name!r} is already bound to {binding.geometry_property!r}; "
            f"attach the polygons to that property or unbind the type first"
        )
    if not changed:
        return False
    update_type_definition(
        session,
        type_id=definition.id,
        properties=properties,
        geo_binding=next_binding,
        # Placement is written per entity below, once the polygon is on it.
        defer_geo_placement=True,
    )
    ensure_property_definitions(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entries=[{"name": geometry_property, "type": PROPERTY_TYPE_GEOMETRY}],
    )
    invalidate_geo_bindings(session)
    session.flush()
    return True


def attach_region_geometry(
    session: Session,
    *,
    project: Project,
    kind: str,
    entity_type: str,
    match_by: str = MATCH_BY_NAME,
    code_property: Optional[str] = None,
    geometry_property: str = DEFAULT_GEOMETRY_PROPERTY,
    dry_run: bool = False,
    actor_id: uuid.UUID | None = None,
) -> RegionGeometryReport:
    """Copy the boundary polygons of ``kind`` onto the entities of
    ``entity_type`` that stand for them. Runs under the ambient branch
    scope; on a branch the polygons land on working copies."""

    if match_by not in (MATCH_BY_NAME, MATCH_BY_CODE):
        raise RegionGeometryError(f"match_by must be {MATCH_BY_NAME!r} or {MATCH_BY_CODE!r}")
    if match_by == MATCH_BY_CODE and not (code_property or "").strip():
        raise RegionGeometryError("code_property is required when matching by code")
    definition = get_type_definition_by_name(
        session, tenant_id=project.tenant_id, project_id=project.id, name=entity_type
    )
    if definition is None:
        raise RegionGeometryError(f"entity type {entity_type!r} is not defined in this project")
    features = load_region_features(kind)
    report = RegionGeometryReport(kind=kind, entity_type=entity_type, match_by=match_by)
    report.regions = len(features)
    stmt = (
        select(Entity)
        .where(Entity.project_id == project.id)
        .where(Entity.entity_type == entity_type)
        .where(col(Entity.archived_at).is_(None))
        .where(branch_scope_clause(Entity))
    )
    if project.tenant_id is None:
        stmt = stmt.where(col(Entity.tenant_id).is_(None))
    else:
        stmt = stmt.where(Entity.tenant_id == project.tenant_id)
    population = session.exec(select(func.count()).select_from(stmt.subquery())).one()
    if population > ENTITY_CAP:
        raise RegionGeometryError(
            f"entity type {entity_type!r} has {population} entities; the attach walks at most "
            f"{ENTITY_CAP} in one request"
        )
    entities = list(session.exec(stmt).all())
    rows = [
        (
            entity.id,
            entity.canonical_name,
            list(entity.aliases or []),
            dict(entity.properties or {}),
        )
        for entity in entities
    ]
    by_entity, report.unmatched_regions, report.ambiguous_regions = match_entities_to_regions(
        rows, features, match_by=match_by, code_property=code_property
    )
    report.matched = len(by_entity)
    report.entities_without_region = len(entities) - len(by_entity)
    if dry_run or not by_entity:
        return report
    report.binding_declared = _declare_geometry(
        session, project=project, definition=definition, geometry_property=geometry_property
    )
    definitions = property_definitions_for_project(
        session, tenant_id=project.tenant_id, project_id=project.id
    )
    # A geometry property mapped from a source is written to its source cells
    # with the rest, or the whole attach is refused before anything commits.
    owned = owned_property_names(session, [entity for entity in entities if entity.id in by_entity])
    with source_writeback_scope(session):
        for entity in entities:
            feature = by_entity.get(entity.id)
            if feature is None:
                continue
            geometry = feature.get("geometry")
            if not isinstance(geometry, dict):
                continue
            if geometry_property in owned[entity.id]:
                # Set on the entity alone, the owning layer would undo it at
                # the next materialization.
                stored = apply_action_writeback(
                    session,
                    ensure_branch_entity(session, entity),
                    properties={geometry_property: geometry},
                    authority="system",
                    actor_id=actor_id,
                    operation_run_id=None,
                )
                if stored.not_applied:
                    report.hand_edits_kept += 1
                else:
                    report.updated += 1
                continue
            note_source_edit(
                session,
                entity,
                {geometry_property: geometry},
                temporal={},
                actor_id=actor_id,
                operation_run_id=None,
            )
            working = ensure_branch_entity(session, entity)
            properties = dict(working.properties or {})
            properties[geometry_property] = geometry
            working.properties = properties
            session.add(working)
            session.flush()
            sync_entity_property_values(session, working, definitions_by_name=definitions)
            report.updated += 1
    if report.updated:
        enqueue_network_projection_recompute(
            session, project=project, source="region_geometry_attach"
        )
    return report
