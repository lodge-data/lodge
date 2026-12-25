"""Bounded graph inputs for deterministic ontology operation functions."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.authz.resolver import resolve_project_authz
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.function_graph_config import (
    _DEFAULT_REVIEW_STATUSES,
    _MAX_ENTITIES,
    _MAX_HOPS,
    _MAX_RELATIONSHIPS,
    _bounded_integer,
    validate_graph_snapshot_config,
)
from backend.modules.ontology.operations.function_graph_entities import graph_entities
from backend.modules.ontology.operations.function_graph_relationships import graph_relationships
from backend.modules.ontology.operations.function_graph_selection import select_snapshot_entities
from backend.modules.ontology.operations.function_graph_timeseries import add_timeseries_snapshot
from backend.modules.ontology.operations.input_snapshots import encode_snapshot
from backend.modules.ontology.operations.protected_values import withheld_record_ids
from backend.modules.ontology.record_rendering import (
    admit_rendered,
    entity_fields,
    relationship_fields,
)
from backend.modules.permissions.data_access.record_admission import (
    UngovernedSession,
    assert_governed,
)


def graph_snapshot_input(
    session: Session,
    *,
    run: OntologyOperationRun,
    target: Entity,
    config: dict[str, Any],
    as_of: datetime | None = None,
    check_cancel: Callable[[], None] | None = None,
) -> tuple[dict[str, Any], bytes, str]:
    """Resolve the exact graph visible to a function, failing rather than truncating.

    The traversal reads on the run's governed session, so row-level security
    decides which relationships and entities its principal can see. A visible
    record holding a protected value the principal may not read fails the whole
    input rather than handing the function a partial record.

    Returns the snapshot, its canonical bytes, and their SHA-256; the bytes are
    the one serialization the run stores and verifies.
    """

    validate_graph_snapshot_config(config)
    _require_governed(session)
    # Every source row is locked for update as it is read, so its content and the
    # requirements stored with the snapshot describe the same committed state:
    # writers of a collected record, or of its children, wait for this run.
    session.flush()
    session.refresh(target, with_for_update=True)
    direction = str(config.get("direction", "both"))
    max_hops = _bounded_integer(config, "max_hops", default=4, upper=_MAX_HOPS)
    max_entities = _bounded_integer(config, "max_entities", default=256, upper=_MAX_ENTITIES)
    max_relationships = _bounded_integer(
        config,
        "max_relationships",
        default=1_024,
        upper=_MAX_RELATIONSHIPS,
    )
    relationship_types = config.get("relationship_types")
    entity_property_fields = config.get("entity_property_fields")
    root_entity_property_fields = config.get("root_entity_property_fields")
    relationship_property_fields = config.get("relationship_property_fields")
    review_statuses = config.get("review_statuses", _DEFAULT_REVIEW_STATUSES)

    entities: dict[uuid.UUID, Entity] = {target.id: target}
    relationships: dict[uuid.UUID, EntityRelationship] = {}
    frontier = {target.id}
    for _depth in range(max_hops):
        if check_cancel is not None:
            check_cancel()
        if not frontier:
            break
        rows = graph_relationships(
            session,
            run,
            frontier,
            direction,
            relationship_types,
            review_statuses,
            max_relationships,
        )
        if not session.scalar(
            text(
                "SELECT lodge_graph_input_complete(:project,CAST(:frontier AS uuid[]),"
                "CAST(:visible AS uuid[]),:direction,CAST(:types AS text[]),"
                "CAST(:statuses AS text[]),:branch)"
            ),
            {
                "project": run.project_id,
                "frontier": list(frontier),
                "visible": [row.id for row in rows],
                "direction": direction,
                "types": relationship_types,
                "statuses": review_statuses,
                "branch": current_project_branch_id(),
            },
        ):
            raise OperationValidationError("function input includes records you can't read")
        for relationship in rows:
            relationships[relationship.id] = relationship
        if len(relationships) > max_relationships:
            raise OperationValidationError(
                "function graph snapshot exceeds "
                f"max_relationships={max_relationships}; narrow the configured traversal"
            )

        candidate_ids: set[uuid.UUID] = set()
        for relationship in rows:
            candidate_ids.add(relationship.from_entity_id)
            candidate_ids.add(relationship.to_entity_id)
        candidate_ids.difference_update(entities)
        if not candidate_ids:
            frontier = set()
            continue
        discovered = graph_entities(session, run, candidate_ids)
        discovered_by_id = {entity.id: entity for entity in discovered}
        if candidate_ids.difference(discovered_by_id):
            raise OperationValidationError(
                "function graph snapshot contains a relationship to an unavailable entity"
            )
        entities.update(discovered_by_id)
        if len(entities) > max_entities:
            raise OperationValidationError(
                "function graph snapshot exceeds "
                f"max_entities={max_entities}; narrow the configured traversal"
            )
        frontier = set(discovered_by_id)

    _require_project_actor(session, run=run)
    rendered_entities, rendered_relationships = _render_snapshot_inputs(
        session,
        run=run,
        entities=entities,
        relationships=relationships,
    )

    snapshot: dict[str, Any] = {
        "schema_version": 1,
        "root_entity_id": str(target.id),
        "entities": [
            _entity_payload(
                entity,
                rendered_entities[entity.id],
                property_fields=_selected_property_fields(
                    root_entity_property_fields
                    if entity.id == target.id and root_entity_property_fields is not None
                    else entity_property_fields,
                    entity.entity_type,
                ),
            )
            for entity in _ordered(entities.values())
        ],
        "relationships": [
            _relationship_payload(
                relationship,
                rendered_relationships[relationship.id],
                property_fields=_selected_property_fields(
                    relationship_property_fields,
                    relationship.relationship_type,
                ),
            )
            for relationship in _ordered(relationships.values())
        ],
        "traversal": {
            "direction": direction,
            "max_hops": max_hops,
            "relationship_types": relationship_types,
            "review_statuses": review_statuses,
            "entity_property_fields": entity_property_fields,
            **(
                {"root_entity_property_fields": root_entity_property_fields}
                if root_entity_property_fields is not None
                else {}
            ),
            "relationship_property_fields": relationship_property_fields,
        },
    }
    if check_cancel is not None:
        check_cancel()
    add_timeseries_snapshot(
        session,
        snapshot=snapshot,
        entities=entities,
        tenant_id=run.tenant_id,
        fields=config.get("timeseries_property_fields"),
        as_of=as_of,
        origin_keys=tuple(run.origin_api_key_ids or ()),
    )
    if check_cancel is not None:
        check_cancel()
    if config.get("timeseries_property_fields") is not None:
        snapshot["traversal"]["timeseries_property_fields"] = config["timeseries_property_fields"]
    select_snapshot_entities(snapshot, config.get("entity_property_matches_root"))
    encoded, sha256 = encode_snapshot(snapshot)
    return snapshot, encoded, sha256


def operation_target_input(
    session: Session,
    *,
    run: OntologyOperationRun,
    target: Entity,
) -> dict[str, Any]:
    """Render a function target under the same fail-closed rule as its graph."""

    _require_governed(session)
    _require_project_actor(session, run=run)
    rendered_entities, _ = _render_snapshot_inputs(
        session,
        run=run,
        entities={target.id: target},
        relationships={},
    )
    rendered = rendered_entities[target.id]
    return {
        "kind": "operation_target",
        "entity_id": str(target.id),
        "entity_type": target.entity_type,
        "canonical_name": rendered.get("canonical_name"),
        "properties": rendered.get("properties") or {},
    }


def _selected_property_fields(
    projection: dict[str, list[str]] | None,
    selector: str,
) -> frozenset[str] | None:
    if projection is None:
        return None
    fields = projection.get(selector)
    if fields is None:
        fields = projection.get("*")
    return None if fields is None else frozenset(fields)


def _require_governed(session: Session) -> None:
    try:
        assert_governed(session)
    except UngovernedSession as exc:
        raise OperationValidationError(
            "function graph input must be read as the operation's principal"
        ) from exc


def _require_project_actor(session: Session, *, run: OntologyOperationRun) -> None:
    """The run must be attributed to a person who can still reach the project."""

    actor_id = run.approved_by or run.executed_by or run.proposed_by
    actor = session.get(User, actor_id) if actor_id is not None else None
    authz = (
        resolve_project_authz(session, run.project_id, actor, is_admin=bool(actor.is_admin))
        if actor is not None
        else None
    )
    if actor is None or authz is None:
        raise OperationValidationError(
            "function graph snapshot requires a project-authorized operation actor"
        )


def _render_snapshot_inputs(
    session: Session,
    *,
    run: OntologyOperationRun,
    entities: dict[uuid.UUID, Entity],
    relationships: dict[uuid.UUID, EntityRelationship],
) -> tuple[dict[uuid.UUID, dict[str, Any]], dict[uuid.UUID, dict[str, Any]]]:
    """Render the function input and reject every partial view.

    Readable protected values are rejoined; a record holding one the principal
    may not read, or one a public read refuses, fails the whole input.
    """

    if withheld_record_ids(session, AssetKind.ENTITY, list(entities)) or withheld_record_ids(
        session, AssetKind.RELATIONSHIP, list(relationships)
    ):
        raise OperationValidationError(
            "function graph snapshot includes properties outside the operation actor's read scope"
        )
    rendered_entities = {
        row["id"]: row
        for row in admit_rendered(
            session,
            AssetKind.ENTITY,
            run.project_id,
            [entity_fields(entity) for entity in entities.values()],
        )
    }
    rendered_relationships = {
        row["id"]: row
        for row in admit_rendered(
            session,
            AssetKind.RELATIONSHIP,
            run.project_id,
            [relationship_fields(relationship) for relationship in relationships.values()],
        )
    }
    if len(rendered_entities) != len(entities) or len(rendered_relationships) != len(relationships):
        raise OperationValidationError(
            "function graph snapshot includes records outside the operation actor's read scope"
        )
    return rendered_entities, rendered_relationships


def _ordered(rows):
    return sorted(rows, key=lambda row: str(row.id))


def _entity_payload(
    entity: Entity,
    rendered: dict[str, Any],
    *,
    property_fields: frozenset[str] | None = None,
) -> dict[str, Any]:
    return {
        "id": str(entity.id),
        "entity_type": entity.entity_type,
        "canonical_name": rendered.get("canonical_name"),
        "properties": _project_properties(rendered, property_fields),
        "updated_at": entity.updated_at.isoformat(),
    }


def _relationship_payload(
    relationship: EntityRelationship,
    rendered: dict[str, Any],
    *,
    property_fields: frozenset[str] | None = None,
) -> dict[str, Any]:
    return {
        "id": str(relationship.id),
        "from_entity_id": str(relationship.from_entity_id),
        "to_entity_id": str(relationship.to_entity_id),
        "relationship_type": rendered.get("relationship_type"),
        "properties": _project_properties(rendered, property_fields),
        "updated_at": relationship.updated_at.isoformat(),
    }


def _project_properties(
    rendered: dict[str, Any],
    property_fields: frozenset[str] | None,
) -> dict[str, Any]:
    properties = rendered.get("properties") or {}
    if property_fields is None:
        return properties
    return {key: value for key, value in properties.items() if key in property_fields}


__all__ = [
    "graph_snapshot_input",
    "operation_target_input",
    "validate_graph_snapshot_config",
]
