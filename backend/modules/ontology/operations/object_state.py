"""Operational state helpers shared by operation services."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

from sqlmodel import Session, col, or_, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import (
    is_main_owned,
    is_owned_by,
    owner_of,
)
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_operations import OntologyObjectState
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.merged_object_state import (
    inherited_state_rows,
    state_owner,
)
from backend.modules.ontology.operations.object_state_ensure import (
    ensure_object_state as ensure_object_state,
)
from backend.modules.ontology.operations.protected_values import withheld_disclosure_ids
from backend.modules.ontology.operations.query_filters import tenant_filter
from backend.modules.project_branches.branches import record_branch_change
from backend.modules.project_branches.copy_on_write import (
    branch_kind_scope_clause,
    ensure_working_copy,
    record_working_copy_change,
)
from backend.modules.project_branches.copy_on_write_bulk import ensure_working_copies


def ensure_branch_entity(
    session: Session, entity: Entity, *, allow_archived: bool = False
) -> Entity:
    """Return a writable entity and keep its branch graph internally coherent.

    ``allow_archived`` forks an archived Main entity (see ``ensure_working_copy``).

    Copying an inherited entity changes its physical id. Every visible adjacent
    relationship therefore becomes a branch working copy whose matching
    endpoint points at the entity working copy. This mirrors a Git checkout:
    graph reads in the branch never mix a changed node with a hidden Main edge.
    """

    working = ensure_working_copy(
        session,
        entity,
        resource_kind="entity",
        display_name=entity.canonical_name,
        allow_archived=allow_archived,
    )
    branch_id = current_project_branch_id()
    if branch_id is None or working.id == entity.id:
        return working

    logical_entity_id = entity.id
    adjacent = session.exec(
        select(EntityRelationship)
        .where(EntityRelationship.project_id == entity.project_id)
        .where(
            or_(
                col(EntityRelationship.from_entity_id).in_({logical_entity_id, working.id}),
                col(EntityRelationship.to_entity_id).in_({logical_entity_id, working.id}),
            )
        )
        .where(branch_kind_scope_clause(EntityRelationship, resource_kind="relationship"))
        .execution_options(include_all_project_branches=True)
    ).all()
    for relationship in adjacent:
        branch_relationship = ensure_branch_relationship(session, relationship)
        changed = False
        if branch_relationship.from_entity_id == logical_entity_id:
            branch_relationship.from_entity_id = working.id
            changed = True
        if branch_relationship.to_entity_id == logical_entity_id:
            branch_relationship.to_entity_id = working.id
            changed = True
        if changed:
            session.add(branch_relationship)
            record_working_copy_change(
                session,
                branch_relationship,
                resource_kind="relationship",
                display_name=branch_relationship.relationship_type,
                details={"source": "entity_copy_on_write"},
            )
    return working


def ensure_branch_entities(session: Session, entities: Sequence[Entity]) -> list[Entity]:
    """Batch entity copy-on-write, including the visible adjacent graph."""

    working_entities = ensure_working_copies(
        session,
        entities,
        resource_kind="entity",
        display_name=lambda entity: entity.canonical_name,
    )
    logical_to_working = {
        original.id: working.id
        for original, working in zip(entities, working_entities, strict=True)
        if original.id != working.id
    }
    branch_id = current_project_branch_id()
    if branch_id is None or not logical_to_working:
        return working_entities
    endpoint_ids = set(logical_to_working) | set(logical_to_working.values())
    adjacent = session.exec(
        select(EntityRelationship)
        .where(col(EntityRelationship.project_id).in_({entity.project_id for entity in entities}))
        .where(
            or_(
                col(EntityRelationship.from_entity_id).in_(endpoint_ids),
                col(EntityRelationship.to_entity_id).in_(endpoint_ids),
            )
        )
        .where(branch_kind_scope_clause(EntityRelationship, resource_kind="relationship"))
        .execution_options(include_all_project_branches=True)
    ).all()
    branch_relationships = ensure_working_copies(
        session,
        adjacent,
        resource_kind="relationship",
        display_name=lambda relationship: relationship.relationship_type,
    )
    for relationship in branch_relationships:
        relationship.from_entity_id = logical_to_working.get(
            relationship.from_entity_id, relationship.from_entity_id
        )
        relationship.to_entity_id = logical_to_working.get(
            relationship.to_entity_id, relationship.to_entity_id
        )
        session.add(relationship)
    return working_entities


def ensure_branch_relationship(
    session: Session,
    relationship: EntityRelationship,
) -> EntityRelationship:
    """Return the relationship's writable row in the checked-out branch."""

    return ensure_working_copy(
        session,
        relationship,
        resource_kind="relationship",
        display_name=relationship.relationship_type,
    )


def delete_branch_relationship(session: Session, relationship: EntityRelationship) -> None:
    """Delete a relationship in the current tree without touching inherited Main."""

    branch_id = current_project_branch_id()
    if branch_id is None or is_owned_by(relationship, branch_id):
        session.delete(relationship)
        return
    if not is_main_owned(relationship):
        raise ValueError("relationship belongs to another project branch")
    record_branch_change(
        session,
        project_id=relationship.project_id,
        tenant_id=relationship.tenant_id,
        resource_kind="relationship",
        resource_id=relationship.id,
        logical_resource_id=relationship.id,
        display_name=relationship.relationship_type,
        change_type="deleted",
        details={"source": "ontology_operation"},
    )


def current_state_for_entity(session: Session, entity: Entity) -> str | None:
    """The state the execution gate evaluates the entity at, without writes.

    Mirrors ``ensure_object_state``: an existing state row wins; an entity
    that never entered the machine is evaluated at the state
    ``ensure_object_state`` would assign it (the type's initial state).
    Discovery paths use this instead of ``ensure_object_state`` because
    listing available operations must never create state rows.
    An unreadable state mirror returns ``None``; it does not establish an initial state.
    A survivor with no row of its own is in its foldable member's state (see
    ``merged_object_state``), never back at the initial state because of a merge.
    A merged-away entity with no row of its own is evaluated at its
    survivor's state.
    """
    if entity.id in withheld_disclosure_ids(
        session, entity.project_id, AssetKind.ENTITY, [entity.id]
    ):
        return None
    stmt = select(OntologyObjectState.state).where(OntologyObjectState.entity_id == entity.id)
    stmt = tenant_filter(stmt, OntologyObjectState, entity.tenant_id)
    existing = session.exec(stmt).first()
    if existing is not None:
        return existing
    # Only a stateless entity pays for the merge lookups: a stateful one is
    # answered by its own row above.
    owner = state_owner(session, entity)
    if owner.id != entity.id:
        return current_state_for_entity(session, owner)
    inherited = inherited_state_rows(
        session, project_id=entity.project_id, tenant_id=entity.tenant_id, entity_ids=[entity.id]
    ).get(entity.id)
    if inherited is not None:
        if inherited.entity_id in withheld_disclosure_ids(
            session, entity.project_id, AssetKind.ENTITY, [inherited.entity_id]
        ):
            return None
        return inherited.state
    return initial_state_for_entity(session, entity)


def active_entity_type_named(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    name: str,
) -> EntityTypeDefinition | None:
    """The active definition of ``name`` as the current branch scope sees it.

    Inside a branch this is the branch's working copy when it has one, and a
    type the branch deprecated reads as inactive rather than as Main's row.
    Outside a branch only Main's row is visible, never another branch's.
    """
    from backend.modules.ontology.entity_types.crud import get_type_definition_by_name

    definition = get_type_definition_by_name(
        session, tenant_id=tenant_id, project_id=project_id, name=name
    )
    if definition is None or definition.deprecated_at is not None:
        return None
    return definition


def active_entity_type_for_entity(
    session: Session,
    entity: Entity,
) -> EntityTypeDefinition | None:
    return active_entity_type_named(
        session,
        tenant_id=entity.tenant_id,
        project_id=entity.project_id,
        name=entity.entity_type,
    )


def validate_entity_state(session: Session, entity: Entity, state: str) -> None:
    entity_type = active_entity_type_for_entity(session, entity)
    if entity_type is None or state not in state_names(entity_type):
        raise OperationValidationError(f"effect state {state!r} is not a declared state")


def is_operational_entity_type(session: Session, entity: Entity) -> bool:
    entity_type = active_entity_type_for_entity(session, entity)
    return bool(entity_type and (entity_type.operational_config or {}).get("enabled"))


def initial_state_for_entity(session: Session, entity: Entity) -> str:
    entity_type = active_entity_type_for_entity(session, entity)
    if entity_type is None:
        return "new"
    return initial_state_for_type(entity_type)


def initial_state_for_type(entity_type: EntityTypeDefinition) -> str:
    config = entity_type.operational_config or {}
    initial_state = config.get("initial_state")
    if isinstance(initial_state, str) and initial_state in state_names(entity_type):
        return initial_state
    states = state_pills_from_config(entity_type.operational_config)
    return str(states[0]["name"]) if states else "new"


def state_display_name_for_type(entity_type: EntityTypeDefinition, state: str) -> str:
    for pill in state_pills_from_config(entity_type.operational_config):
        if pill["name"] == state:
            return str(pill["display_name"])
    return state.replace("_", " ").title()


def state_names(entity_type: EntityTypeDefinition) -> set[str]:
    return {str(pill["name"]) for pill in state_pills_from_config(entity_type.operational_config)}


def require_starting_state(entity_type: EntityTypeDefinition, state: Any, *, field: str) -> str:
    """``state`` as the state new records of ``entity_type`` start in, or a fix-naming error."""
    allowed = state_names(entity_type)
    if not (entity_type.operational_config or {}).get("enabled") or not allowed:
        raise OperationValidationError(
            f"{field} requires an operational entity type; {entity_type.name!r} tracks no states"
        )
    if not isinstance(state, str) or state not in allowed:
        raise OperationValidationError(
            f"{field} must name a declared state of {entity_type.name!r}: "
            f"{', '.join(sorted(allowed))}"
        )
    return state


def state_pills_from_config(config: dict[str, Any] | None) -> list[dict[str, Any]]:
    states = (config or {}).get("states") or []
    pills: list[dict[str, Any]] = []
    for state in states:
        if isinstance(state, str):
            pills.append({"name": state, "display_name": state, "terminal": False})
        elif isinstance(state, dict) and isinstance(state.get("name"), str):
            pills.append(
                {
                    "name": state["name"],
                    "display_name": str(state.get("display_name") or state["name"]),
                    "color": state.get("color") if isinstance(state.get("color"), str) else None,
                    "terminal": bool(state.get("terminal")),
                }
            )
    return pills


STATE_CHANGED_VERB = "ontology.object.state_changed"


def state_change_payload(
    *,
    entity_id: Any,
    entity_type: str,
    from_state: str | None,
    to_state: str,
    actor_kind: str,
    operation_run_id: Any | None,
    project_branch_id: Any | None,
) -> dict[str, Any]:
    """The ``ontology.object.state_changed`` payload, one shape for every writer.

    The single-entity transition and the bulk initial-state entry both emit
    it; the rules dispatcher and the map outbox consumers read it.
    """
    return {
        "entity_id": str(entity_id),
        "entity_type": entity_type,
        "from_state": from_state,
        "to_state": to_state,
        "actor_kind": actor_kind,
        "operation_run_id": str(operation_run_id) if operation_run_id is not None else None,
        "project_branch_id": str(project_branch_id) if project_branch_id is not None else None,
    }


#: Who caused a state change. ``operation`` covers every governed transition;
#: ``materialization`` is ignition, when an ingested object first enters its
#: type's initial state.
STATE_ACTOR_KINDS = ("user", "operation", "rule", "pipeline", "materialization", "system")


def record_state_transition(
    session: Session,
    *,
    object_state: OntologyObjectState,
    entity: Entity,
    to_state: str,
    actor_kind: str = "operation",
    actor_id: Any | None = None,
    operation_run_id: Any | None = None,
) -> None:
    """Move an object to ``to_state`` and make the move observable.

    The single place a state change happens. Before this, three call sites each
    assigned ``object_state.state`` directly and none of them announced it, so
    nothing downstream could react and "how long has this been here" had no
    answer. Routing all of them through one helper is what makes the state
    machine addressable at all; three copies would drift the moment a fourth
    writer appeared.

    Three things happen together, in this order, and a caller cannot get one
    without the others:

    1. the live row moves, recording where it came from and when it arrived
    2. an append-only transition row lands -- the durable history, because
       ``domain_events`` is age-purged without a guard
    3. ``ontology.object.state_changed`` is emitted -- the notification the
       rules dispatcher and the existing webhook/notification consumers read

    A no-op move (``to_state`` equal to the current state) is dropped rather
    than recorded. Re-announcing a state an object is already in would fire
    every ``state_entered`` rule watching it a second time, and the occurrence
    key would not dedupe it because the entry moment genuinely did not change.
    """
    from datetime import datetime, timezone

    if actor_kind not in STATE_ACTOR_KINDS:
        raise OperationValidationError(f"unknown state actor kind {actor_kind!r}")

    stmt = (
        select(OntologyObjectState)
        .where(col(OntologyObjectState.id) == object_state.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    stmt = tenant_filter(stmt, OntologyObjectState, entity.tenant_id)
    locked_state = session.exec(stmt).first()
    if locked_state is None:
        raise OperationValidationError("operational state became unavailable")
    object_state = locked_state

    from_state = object_state.state
    if from_state == to_state:
        # No transition to announce, but the governance stamp still belongs to
        # this run: ``control_tool`` refuses an agent override when it is set,
        # and dropping it on a re-affirming operation would quietly open that
        # door. Announce nothing, record the ownership.
        if operation_run_id is not None:
            object_state.updated_by_operation_run_id = operation_run_id
            session.add(object_state)
        return

    entered_at = datetime.now(timezone.utc)
    object_state.previous_state = from_state
    object_state.state = to_state
    object_state.state_entered_at = entered_at
    if operation_run_id is not None:
        object_state.updated_by_operation_run_id = operation_run_id
    session.add(object_state)
    _announce_transition(
        session,
        object_state=object_state,
        entity=entity,
        from_state=from_state,
        to_state=to_state,
        entered_at=entered_at,
        actor_kind=actor_kind,
        actor_id=actor_id,
        operation_run_id=operation_run_id,
    )


def _announce_transition(
    session: Session,
    *,
    object_state: OntologyObjectState,
    entity: Entity,
    from_state: str | None,
    to_state: str,
    entered_at: Any,
    actor_kind: str,
    actor_id: Any | None,
    operation_run_id: Any | None,
) -> None:
    """Write the history row and emit the event for one transition.

    Shared by an ordinary move and by initial entry, which differs only in
    having no predecessor state. Kept separate from the live-row update so
    initial entry does not have to route through a move helper that would
    correctly refuse it as a no-op.
    """
    from backend.models.knowledge.ontology_operations import OntologyObjectStateTransition
    from backend.modules.events.bus import build_domain_event, publish_and_persist

    # A merged branch's state rows are Main's; their history must be Main's too
    # or Main never sees it (transitions are branch history, not layered).
    owner = owner_of(object_state, session)
    event = publish_and_persist(
        session,
        build_domain_event(
            actor_id=actor_id,
            verb=STATE_CHANGED_VERB,
            asset_kind="entity",
            asset_id=object_state.entity_id,
            project_id=entity.project_id,
            tenant_id=entity.tenant_id,
            payload=state_change_payload(
                entity_id=object_state.entity_id,
                entity_type=object_state.entity_type,
                from_state=from_state,
                to_state=to_state,
                actor_kind=actor_kind,
                operation_run_id=operation_run_id,
                project_branch_id=owner,
            ),
        ),
    )
    session.add(
        OntologyObjectStateTransition(
            tenant_id=entity.tenant_id,
            project_id=entity.project_id,
            entity_id=object_state.entity_id,
            entity_type=object_state.entity_type,
            from_state=from_state,
            to_state=to_state,
            entered_at=entered_at,
            actor_kind=actor_kind,
            actor_id=actor_id,
            operation_run_id=operation_run_id,
            source_domain_event_id=event.id,
            project_branch_id=owner,
        )
    )
