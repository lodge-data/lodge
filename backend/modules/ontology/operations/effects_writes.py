"""Row-level writes for typed graph effect execution."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any, Literal

from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.modules.ontology.entity_profiles.hand_edits import PersonDecision
from backend.modules.ontology.entity_profiles.ownership import apply_action_writeback
from backend.modules.ontology.geo.bindings import geo_bindings_for_project
from backend.modules.ontology.geo.writer import sync_geo_positions_for_entities
from backend.modules.ontology.operations.authority import (
    run_write_authority,
)
from backend.modules.ontology.operations.effects_lineage import (
    _record_operation_property_update_lineage,
)
from backend.modules.ontology.operations.effects_state import record_operation_state_transition
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.object_state import (
    ensure_branch_entity,
    ensure_object_state,
    validate_entity_state,
)
from backend.modules.ontology.operations.protected_values import effect_properties
from backend.modules.ontology.projection.contract import (
    ProjectionEnvelope,
    projection_column_values,
)


def write_effect_properties(
    session: Session,
    *,
    run: OntologyOperationRun,
    entity: Entity,
    properties: dict[str, Any],
    decisions: Mapping[str, PersonDecision],
    authority: Literal["principal", "system"],
    envelope: ProjectionEnvelope | None,
    effect_index: int,
    effective_at: datetime | None = None,
) -> dict[str, Any]:
    """Write an effect's ``properties`` as action-owned values; what the effect reports.

    ``properties`` in the report are the ones the record now shows, and
    ``not_applied`` names the rest. The run's lineage claims only the former.
    """
    written = apply_action_writeback(
        session,
        entity,
        authority=authority,
        properties=properties,
        actor_id=run.executed_by or run.approved_by or run.proposed_by,
        operation_run_id=run.id,
        projection_envelope=envelope,
        effective_at=effective_at,
        person_decisions=decisions,
    )
    applied = written.applied(properties)
    if applied:
        _mark_operation_write(
            entity,
            envelope,
            output_locator={"properties": sorted(str(key) for key in applied)},
        )
        _record_operation_property_update_lineage(
            session,
            run=run,
            entity=entity,
            effect_index=effect_index,
            properties=applied,
        )
    session.add(entity)
    return {
        "properties": applied,
        **({"not_applied": sorted(written.not_applied)} if written.not_applied else {}),
    }


def _apply_entity_state_update(
    session: Session,
    run: OntologyOperationRun,
    entity: Entity,
    *,
    kind: str,
    props: dict[str, Any],
    decisions: Mapping[str, PersonDecision],
    state: str | None,
    is_target: bool,
    envelope: ProjectionEnvelope | None,
    authority: Literal["principal", "system"],
    effect_index: int,
    effective_at: datetime,
) -> dict[str, Any]:
    """Apply an ``update_entity``/``update_entity_state`` effect to ONE entity.

    Shared by the single-entity refs and every entity a ``linked_all:<rel>`` ref
    fans out to, so each recipient gets the exact same treatment the target
    parish already gets.

    Every update is real in the checked-out branch. Inherited Main entities are
    transparently copied before mutation.
    """
    if state is not None:
        validate_entity_state(session, entity, state)
    entity = ensure_branch_entity(session, entity)
    written: dict[str, Any] = {"properties": {}}
    if props:
        # Through the action layer: writing ``entity.properties`` directly put
        # an operation's decision in storage that tabular materialization owns
        # and purges, and let it outrank a human correction.
        written = write_effect_properties(
            session,
            run=run,
            entity=entity,
            properties=props,
            decisions=decisions,
            authority=authority,
            envelope=envelope,
            effect_index=effect_index,
            effective_at=effective_at,
        )
        # This path writes ``properties`` directly rather than through
        # ``sync_entity_property_values``, so an operation that corrects a
        # facility's coordinates would otherwise leave the map showing the old
        # position. ``entity`` is already the branch working copy here, so the
        # placement lands in the branch the operation is running in.
        sync_geo_positions_for_entities(
            session,
            [entity],
            bindings_by_type=geo_bindings_for_project(
                session,
                project_id=entity.project_id,
                tenant_id=entity.tenant_id,
            ),
        )
    if state is not None:
        object_state = ensure_object_state(
            session,
            entity,
            actor_kind="operation",
            actor_id=run.executed_by or run.approved_by or run.proposed_by,
            operation_run_id=run.id,
        )
        record_operation_state_transition(
            session,
            run=run,
            entity=entity,
            object_state=object_state,
            to_state=state,
            is_target=is_target,
        )
    return {
        "kind": kind,
        "entity_id": str(entity.id),
        **written,
        "state": state,
    }


def swap_entity_properties(
    session: Session,
    *,
    left: Entity,
    right: Entity,
    property_names: list[str],
    decisions: Mapping[str, PersonDecision],
    run: OntologyOperationRun,
    envelope: ProjectionEnvelope | None,
    effect_index: int,
) -> dict[str, Any]:
    """Atomically exchange existing property values on two visible entities.

    Both rows become branch working copies before they are locked. Lock order is
    deterministic so concurrent swaps cannot deadlock or calculate from stale
    client values. Missing properties fail before either row is changed, and a
    value one side does not take fails the swap, since half of one is not a swap.
    """
    if left.id == right.id:
        raise OperationValidationError("property swap requires two distinct entities")
    if left.entity_type != right.entity_type:
        raise OperationValidationError("property swap requires entities of the same type")

    left = ensure_branch_entity(session, left)
    right = ensure_branch_entity(session, right)
    session.flush()
    ids = sorted((left.id, right.id), key=str)
    locked = list(
        session.exec(
            select(Entity)
            .where(col(Entity.id).in_(ids))
            .order_by(col(Entity.id))
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        ).all()
    )
    by_id = {row.id: row for row in locked}
    if len(by_id) != 2:
        raise OperationValidationError("property swap entity became unavailable")
    left = by_id[left.id]
    right = by_id[right.id]
    left_properties = effect_properties(session, left, property_names)
    right_properties = effect_properties(session, right, property_names)
    missing = [
        name
        for name in property_names
        if name not in left_properties or name not in right_properties
    ]
    if missing:
        names = ", ".join(repr(name) for name in missing)
        raise OperationValidationError(f"property swap requires both entities to define {names}")

    before = {
        "left": {name: left_properties[name] for name in property_names},
        "right": {name: right_properties[name] for name in property_names},
    }
    for name in property_names:
        left_properties[name], right_properties[name] = (
            right_properties[name],
            left_properties[name],
        )
    # Both sides are action-owned after a swap: the exchanged values are a
    # governed decision, not source data, and each entity records its own.
    # One run, one authority: resolving per write would repeat three uncached
    # authz queries for an answer that cannot differ between the two sides.
    authority = run_write_authority(session, run)
    for side, values in ((left, left_properties), (right, right_properties)):
        written = write_effect_properties(
            session,
            run=run,
            entity=side,
            properties={name: values[name] for name in property_names},
            decisions=decisions,
            authority=authority,
            envelope=envelope,
            effect_index=effect_index,
        )
        if kept := written.get("not_applied"):
            names = ", ".join(repr(name) for name in kept)
            raise OperationValidationError(
                f"These values were not swapped, because a person edited {names} by hand on one "
                "of the records and only a later decision by a person replaces a hand edit."
            )
    return {
        "left_entity_id": str(left.id),
        "right_entity_id": str(right.id),
        "properties": property_names,
        "before": before,
        "after": {
            "left": {name: left_properties[name] for name in property_names},
            "right": {name: right_properties[name] for name in property_names},
        },
    }


def _mark_operation_write(
    row: Entity | EntityRelationship,
    envelope: ProjectionEnvelope | None,
    *,
    output_locator: dict[str, Any],
) -> None:
    for key, value in projection_column_values(
        envelope,
        output_locator=output_locator,
    ).items():
        if getattr(row, key, None) != value:
            setattr(row, key, value)
