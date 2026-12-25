"""Geofences: a drawn ring promoted into an ontology object.

A lasso is ephemeral by design and stays that way -- a throwaway ring is the
fastest way to ask "what is in here", and it should cost nothing to draw and
nothing to discard. What it cannot do is be the subject of a sentence. "A truck
entered the yard" and "a container has sat in quarantine for three days" are
statements ABOUT a named, durable thing, and there is nothing durable in a
snapshot blob on a pane.

So a geofence is an ENTITY, of an ordinary registered type, and that is the
whole argument for this module over a bespoke ``geofences`` table. The type
declares the standard ``geojson`` geo binding over its ``boundary`` property,
which means the fence renders on the map, answers a region select, and clips a
DataTable with zero new code: ``geo/placement._resolve_geometry`` is generic
shapely and does not care that the shape happens to be a fence.

STRATUM IS LOAD-BEARING, not bookkeeping. ``world`` types are what entity
resolution merges, and two facilities both called "Yard A" at two different
plants are exactly the pair a resolver is built to collapse. Collapsing two
fences means one polygon where there were two, silently, and every rule hanging
off either one starts firing about the wrong place. ``operational`` types are
never resolved, which is the only correct answer here.

The ephemeral lasso is NOT auto-migrated into objects. Persisted ``geo_region``
snapshots are unnamed, one per pane, and frequently mid-edit; minting an object
from each would fill the graph with hundreds of "Region 3"s that the ontology
then has opinions about. Promotion is explicit and named, or it does not
happen.
"""

from __future__ import annotations

import uuid
from typing import Any, Optional

from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    GEO_BINDING_KIND_GEOJSON,
    PROPERTY_TYPE_ENUM,
    PROPERTY_TYPE_GEOMETRY,
    PROPERTY_TYPE_STRING,
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.modules.ontology.foreign_inbound import (
    GEOFENCE_ARCHIVED_REASON,
    tombstone_archived_with_inbound_links,
)
from backend.modules.ontology.geo.bindings import geo_binding_from_config
from backend.modules.ontology.geo.polygon import DecodedPolygon
from backend.modules.ontology.geo.writer import sync_geo_positions_for_entities

#: The registered type name. One per project, created on first use.
GEOFENCE_ENTITY_TYPE = "geofence"

#: The geometry property the geo binding resolves. Named on the type, so the
#: generic placement pipeline finds it without knowing what a fence is.
GEOFENCE_BOUNDARY_PROPERTY = "boundary"

#: What the zone MEANS, which is the operator's statement of intent rather than
#: anything the containment test reads. Containment is one predicate; whether
#: being inside is good, bad, timed, or routed is the rule author's business,
#: and recording it on the object is what lets a reader understand an alert
#: without opening the rule.
GEOFENCE_ZONE_KINDS: tuple[str, ...] = ("inclusion", "exclusion", "dwell", "corridor")

GEOFENCE_STATE_ACTIVE = "active"
GEOFENCE_STATE_ARCHIVED = "archived"

#: Longest fence name we store, matching ``entities.canonical_name``.
GEOFENCE_NAME_MAX_LENGTH = 512

#: Stamped on every fence's projection run, so "where did this object come
#: from" is answerable for a drawn zone exactly as it is for an extracted one.
GEOFENCE_PROJECTOR_ID = "geofence_manual"

GEOFENCE_GEO_BINDING: dict[str, Any] = {
    "kind": GEO_BINDING_KIND_GEOJSON,
    "geometry_property": GEOFENCE_BOUNDARY_PROPERTY,
}

GEOFENCE_PROPERTIES: list[dict[str, Any]] = [
    {
        "name": GEOFENCE_BOUNDARY_PROPERTY,
        "type": PROPERTY_TYPE_GEOMETRY,
        "required": True,
        "description": "The zone's ring, as GeoJSON. The geo binding resolves it.",
    },
    {
        "name": "zone_kind",
        "type": PROPERTY_TYPE_ENUM,
        "required": True,
        "enum_values": list(GEOFENCE_ZONE_KINDS),
        "temporal": False,
        "description": "What being inside this zone means to the operator.",
    },
    {
        "name": "notes",
        "type": PROPERTY_TYPE_STRING,
        "required": False,
        "temporal": False,
        "description": "Free-text operator note.",
    },
]

#: A fence is either standing or retired. Two states and no more: a fence with
#: a rich lifecycle would be a process object, and this one is a place.
GEOFENCE_OPERATIONAL_CONFIG: dict[str, Any] = {
    "enabled": True,
    "initial_state": GEOFENCE_STATE_ACTIVE,
    "states": [
        {"name": GEOFENCE_STATE_ACTIVE, "display_name": "Active"},
        {"name": GEOFENCE_STATE_ARCHIVED, "display_name": "Archived", "terminal": True},
    ],
}


class GeofenceError(ValueError):
    """The caller's geofence request is not usable. Always a 422."""


def ensure_geofence_type(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    created_by: uuid.UUID | None = None,
) -> EntityTypeDefinition:
    """The project's ``geofence`` type, created on first use.

    Created through ``create_type_definition`` rather than by inserting the row,
    so the fence type passes the same property, stratum and geo-binding
    validators every hand-authored type does. A type minted around the
    validators would be the one type in the registry nobody had checked.
    """

    from backend.modules.ontology.entity_types import (
        create_type_definition,
        get_type_definition_by_name,
    )

    existing = get_type_definition_by_name(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        name=GEOFENCE_ENTITY_TYPE,
    )
    if existing is not None:
        return existing
    return create_type_definition(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        name=GEOFENCE_ENTITY_TYPE,
        display_name="Geofence",
        description=(
            "A named operational zone. Entities whose placement intersects its "
            "boundary are its occupants, and zone rules fire on that."
        ),
        properties=GEOFENCE_PROPERTIES,
        operational_config=GEOFENCE_OPERATIONAL_CONFIG,
        geo_binding=GEOFENCE_GEO_BINDING,
        # Never 'world'. Two "Yard A"s at two plants must never be resolved
        # into one polygon; see the module docstring.
        stratum=STRATUM_OPERATIONAL,
        icon="map-pin",
        created_by=created_by,
    )


def create_geofence(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    name: str,
    polygon: DecodedPolygon,
    zone_kind: str,
    notes: str | None = None,
    actor_id: uuid.UUID | None = None,
) -> Entity:
    """Promote a decoded ring into a geofence object, in one transaction.

    ``polygon`` is already through ``decode_request_polygon``: same 20k-vertex,
    256 KB and depth-8 bounds, same ``make_valid`` repair, same winding fix as
    every other drawn region. There is deliberately no second decoder here --
    a fence that accepted a shape region-select would refuse is a fence whose
    alerts nobody can reproduce.

    The entity is created through ``registry.create_entity`` under a projection
    envelope, never by constructing an ``Entity`` here. That is a sacred
    contract (``contracts/ontology/test_ontology_projection_contract``): every
    production graph row carries the run, projector and write scope that
    produced it, so "where did this object come from" has an answer for a fence
    exactly as it does for an extracted one. The envelope is
    ``manual_asserted`` and sourced on the fence's own id, the same shape
    ``api/ontology/manual_writes`` uses, because an operator drawing a zone IS
    the source -- there is no upstream document to point at.

    Three writes, and the caller gets all three or none:

    1. the entity, through the registry
    2. its placement -- the registry's own property-value sync runs
       ``sync_geo_positions_for_entities``, so the fence lands in
       ``entity_geo_positions`` through the one placement writer and is
       immediately visible to region select, the map window and its own sweep
    3. its operational state, through ``ensure_object_state``

    That third step is ``ensure_object_state`` and never ``row.state = ...``.
    Assigning the column directly leaves ``state_entered_at`` unset, which is
    the dwell index, and writes no ``ontology_object_state_transitions`` row,
    so the fence's first moment is invisible to the append-only log and to any
    rule watching for it. ``ensure_object_state`` is ``record_state_transition``'s
    initial-entry half: it announces the arrival with ``from_state`` NULL, the
    one transition with no predecessor.
    """

    cleaned_name = (name or "").strip()
    if not cleaned_name:
        raise GeofenceError("geofence name is required")
    if len(cleaned_name) > GEOFENCE_NAME_MAX_LENGTH:
        raise GeofenceError(
            f"geofence name is {len(cleaned_name)} characters, above the "
            f"{GEOFENCE_NAME_MAX_LENGTH} limit"
        )
    if zone_kind not in GEOFENCE_ZONE_KINDS:
        raise GeofenceError(f"zone_kind must be one of {', '.join(GEOFENCE_ZONE_KINDS)}")

    from backend.core.ontology.registry.core import create_entity
    from backend.modules.assets import AssetKind
    from backend.modules.ontology.operations.object_state import ensure_object_state
    from backend.modules.ontology.projection.contract import (
        REVIEW_STATUS_MANUAL_ASSERTED,
        complete_projection_run,
        start_projection_run,
    )

    type_row = ensure_geofence_type(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        created_by=actor_id,
    )
    if geo_binding_from_config(type_row.geo_binding) is None:
        # Only reachable if an operator cleared the binding off the fence type.
        # Refused rather than written: a fence with no placement row is a fence
        # whose sweep silently never finds anyone, which is worse than no fence.
        raise GeofenceError(
            f"entity type {GEOFENCE_ENTITY_TYPE!r} has no geo_binding, so a geofence "
            "cannot be placed; restore its binding on the boundary property first"
        )

    drawing_id = uuid.uuid4()
    run, envelope = start_projection_run(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        # The drawing IS the source. There is no upstream document behind a
        # fence, so the envelope is sourced on the write's own id, the same
        # shape ``api/ontology/manual_writes`` uses for a hand-authored entity.
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=drawing_id,
        trigger_kind="geofence_create",
        projector_id=GEOFENCE_PROJECTOR_ID,
        write_scope=f"{GEOFENCE_PROJECTOR_ID}:{drawing_id}",
        actor_id=actor_id,
        review_status=REVIEW_STATUS_MANUAL_ASSERTED,
        metadata={"zone_kind": zone_kind, "vertex_count": polygon.vertex_count},
    )
    entity = create_entity(
        session,
        project_id,
        GEOFENCE_ENTITY_TYPE,
        cleaned_name,
        properties={
            # The repaired, oriented GeoJSON, not the caller's bytes: what the
            # sweep evaluates has to be what the decoder blessed.
            GEOFENCE_BOUNDARY_PROPERTY: polygon.geojson,
            "zone_kind": zone_kind,
            "notes": (notes or "").strip() or None,
        },
        projection_envelope=envelope,
        actor_id=actor_id,
    )
    complete_projection_run(session, run, metadata={"geofence_id": str(entity.id)})
    ensure_object_state(session, entity, actor_kind="user", actor_id=actor_id)
    return entity


def archive_geofence(
    session: Session,
    *,
    project_id: uuid.UUID,
    geofence_id: uuid.UUID,
    actor_id: uuid.UUID | None = None,
) -> Entity:
    """Retire a fence: move it to ``archived`` and take it off the map.

    The state move goes through ``record_state_transition``, so the retirement
    lands in the append-only transition log and is announced as a domain event
    like every other state change. A rule watching the fence sees it stop.

    ``archived_at`` is stamped too, which is what actually removes the fence
    from the sweep and from every geographic read: those select on
    ``entities.archived_at IS NULL``, and the placement writer deletes the
    placement row for an archived entity in the same pass.
    """

    from backend.modules.ontology.operations.object_state import (
        ensure_object_state,
        record_state_transition,
    )

    entity = _geofence_or_none(session, project_id=project_id, geofence_id=geofence_id)
    if entity is None:
        raise GeofenceError("geofence not found in this project")
    if entity.archived_at is not None:
        raise GeofenceError("geofence is already archived")

    object_state = ensure_object_state(session, entity, actor_kind="user", actor_id=actor_id)
    record_state_transition(
        session,
        object_state=object_state,
        entity=entity,
        to_state=GEOFENCE_STATE_ARCHIVED,
        actor_kind="user",
        actor_id=actor_id,
    )

    from backend.models.base import utcnow

    entity.archived_at = utcnow()
    session.add(entity)
    session.flush()
    tombstone_archived_with_inbound_links(
        session, project_id, [entity.id], reason=GEOFENCE_ARCHIVED_REASON, actor_id=actor_id
    )
    # The placement writer removes the row for an archived entity, so the fence
    # leaves the map through the same path every other archived entity does.
    type_row = _geofence_type_or_none(session, entity)
    binding = geo_binding_from_config(type_row.geo_binding) if type_row is not None else None
    if binding is not None:
        sync_geo_positions_for_entities(
            session,
            [entity],
            bindings_by_type={GEOFENCE_ENTITY_TYPE: binding},
        )
    return entity


def list_geofences(
    session: Session,
    *,
    project_id: uuid.UUID,
    include_archived: bool = False,
    limit: int = 500,
) -> list[Entity]:
    """The project's fences, newest first. A pure read."""

    statement = (
        select(Entity)
        .where(col(Entity.project_id) == project_id)
        .where(col(Entity.entity_type) == GEOFENCE_ENTITY_TYPE)
        .order_by(col(Entity.created_at).desc())
        .limit(limit)
    )
    if not include_archived:
        statement = statement.where(col(Entity.archived_at).is_(None))
    return list(session.exec(statement).all())


def geofence_payload(session: Session, entity: Entity) -> dict[str, Any]:
    """One fence as the API and the agent both report it.

    One serializer, because an operator and an agent looking at the same fence
    must be looking at the same fields -- including the state, which is what
    tells them whether its rules are still live.
    """

    properties = dict(entity.properties or {})
    from backend.modules.ontology.operations.merged_object_state import effective_state_rows

    # The resolver, not a lookup by id: a fence forked into a branch keeps
    # its Main state until the branch moves it.
    state_row = effective_state_rows(
        session, project_id=entity.project_id, tenant_id=entity.tenant_id, entity_ids=[entity.id]
    ).get(entity.id)
    state = state_row.state if state_row is not None else None
    return {
        "geofence_id": str(entity.id),
        "name": entity.canonical_name,
        "zone_kind": properties.get("zone_kind"),
        "notes": properties.get("notes"),
        "boundary": properties.get(GEOFENCE_BOUNDARY_PROPERTY),
        "state": state or GEOFENCE_STATE_ACTIVE,
        "archived": entity.archived_at is not None,
        "created_at": entity.created_at.isoformat() if entity.created_at else None,
    }


def _geofence_or_none(
    session: Session,
    *,
    project_id: uuid.UUID,
    geofence_id: uuid.UUID,
) -> Optional[Entity]:
    return session.exec(
        select(Entity)
        .where(col(Entity.id) == geofence_id)
        .where(col(Entity.project_id) == project_id)
        .where(col(Entity.entity_type) == GEOFENCE_ENTITY_TYPE)
    ).first()


def _geofence_type_or_none(session: Session, entity: Entity) -> Optional[EntityTypeDefinition]:
    from backend.modules.ontology.entity_types import get_type_definition_by_name

    return get_type_definition_by_name(
        session,
        tenant_id=entity.tenant_id,
        project_id=entity.project_id,
        name=GEOFENCE_ENTITY_TYPE,
    )


__all__ = [
    "GEOFENCE_BOUNDARY_PROPERTY",
    "GEOFENCE_ENTITY_TYPE",
    "GEOFENCE_GEO_BINDING",
    "GEOFENCE_NAME_MAX_LENGTH",
    "GEOFENCE_OPERATIONAL_CONFIG",
    "GEOFENCE_PROJECTOR_ID",
    "GEOFENCE_PROPERTIES",
    "GEOFENCE_STATE_ACTIVE",
    "GEOFENCE_STATE_ARCHIVED",
    "GEOFENCE_ZONE_KINDS",
    "GeofenceError",
    "archive_geofence",
    "create_geofence",
    "ensure_geofence_type",
    "geofence_payload",
    "list_geofences",
]
