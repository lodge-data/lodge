"""The ``create_entity`` effect: one new record, checked and written as any action write."""

from __future__ import annotations

from typing import Any

from sqlmodel import Session

from backend.core.ontology.registry.core import create_entity as registry_create_entity
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.modules.ontology.entity_profiles.action_changes import (
    checked_new_entity_plan,
    record_action_dated_changes,
)
from backend.modules.ontology.operations.effects_context import _EffectContext
from backend.modules.ontology.operations.effects_lineage import _record_operation_entity_lineage
from backend.modules.ontology.operations.effects_parsing import (
    _optional_ref,
    _required_type_name,
)
from backend.modules.ontology.operations.effects_refs import (
    _render_property_map,
    _render_value,
)
from backend.modules.ontology.operations.effects_state import record_operation_state_transition
from backend.modules.ontology.operations.effects_type_lookup import _require_active_entity_type
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.object_state import (
    ensure_object_state,
    require_starting_state,
)
from backend.modules.ontology.projection.contract import ProjectionEnvelope


def execute_create_entity(
    session: Session,
    *,
    operation_type: OntologyOperationTypeDefinition,
    run: OntologyOperationRun,
    context: _EffectContext,
    effect: dict[str, Any],
    kind: str,
    envelope: ProjectionEnvelope | None,
    effect_index: int,
) -> dict[str, Any]:
    """Create the effect's record, its properties checked against its type first.

    Time-varying properties are recorded as dated history holding from when
    the run's effects applied (``context.applied_at``), like every action write.
    """

    entity_type = _required_type_name(effect.get("entity_type"), "entity_type")
    created_type = _require_active_entity_type(session, operation_type, entity_type)
    if "state" in effect:
        require_starting_state(created_type, effect["state"], field="create_entity.state")
    ref = _optional_ref(effect.get("ref"))
    canonical_name = str(
        _render_value(
            effect.get("canonical_name") or {"parameter": "canonical_name"},
            run,
            context,
        )
        or ""
    ).strip()
    if not canonical_name:
        raise OperationValidationError("create_entity.canonical_name resolved to empty")
    props = _render_property_map(effect.get("properties"), run, context)
    plan = checked_new_entity_plan(
        session,
        project_id=run.project_id,
        tenant_id=run.tenant_id,
        entity_type=entity_type,
        properties=props,
        effective_at=context.applied_at,
    )
    actor_id = run.executed_by or run.approved_by or run.proposed_by
    created_entity = registry_create_entity(
        session,
        project_id=run.project_id,
        entity_type=entity_type,
        name=canonical_name,
        properties=plan.flat,
        projection_envelope=envelope,
        actor_id=actor_id,
    )
    record_action_dated_changes(
        session,
        created_entity,
        changes=plan.dated,
        actor_id=actor_id,
        operation_run_id=run.id,
        projection_envelope=envelope,
    )
    _record_operation_entity_lineage(
        session,
        run=run,
        entity=created_entity,
        effect_index=effect_index,
    )
    if created_type.operational_config.get("enabled"):
        object_state = ensure_object_state(
            session,
            created_entity,
            actor_kind="operation",
            actor_id=run.executed_by or run.approved_by or run.proposed_by,
            operation_run_id=run.id,
        )
        if "state" in effect:
            state = effect["state"]
            record_operation_state_transition(
                session,
                run=run,
                entity=created_entity,
                object_state=object_state,
                to_state=state,
                is_target=False,
            )
    elif "state" in effect:
        raise OperationValidationError("create_entity.state requires an operational type")
    if ref:
        context.created_entities[ref] = created_entity
    return {
        "kind": kind,
        "ref": ref,
        "entity_type": entity_type,
        "entity_id": str(created_entity.id),
        "canonical_name": canonical_name,
        "properties": props,
    }


__all__ = ["execute_create_entity"]
