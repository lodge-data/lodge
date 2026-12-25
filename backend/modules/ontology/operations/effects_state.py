"""Operation-driven state changes: where the next state comes from, and when it may move.

Every state change an operation makes (a state effect, a related-entity state,
the operation type's ``resulting_state``) goes through
:func:`record_operation_state_transition`, so a state chosen by a function's
output and a state written as a literal meet exactly the same rules.
"""

from __future__ import annotations

from typing import Any

from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyObjectState,
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.modules.ontology.operations.effects_context import _EffectContext
from backend.modules.ontology.operations.effects_refs import (
    _render_value,
    _unsupplied_parameter,
)
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.object_state import (
    active_entity_type_for_entity,
    record_state_transition,
    state_pills_from_config,
)
from backend.modules.ontology.operations.query_filters import tenant_filter

#: The binding forms a state effect accepts, the same selectors property
#: bindings use. Function outputs reach effects as ``{"parameter": name}``
#: because the function adapter merges its declared ``output_parameters`` into
#: the run's parameters before the effects render.
STATE_BINDING_KEYS = frozenset({"parameter", "target_property", "value"})


def is_state_binding(raw: Any) -> bool:
    return isinstance(raw, dict)


def render_effect_state(
    raw: Any,
    run: OntologyOperationRun,
    context: _EffectContext,
) -> str | None:
    """The state a state effect asks for, or ``None`` for no state change.

    A literal renders to itself. A binding renders like a property value; a
    binding that resolves to null, or names a parameter the run never received,
    renders to ``None`` so the operation's own output decides whether the state
    moves at all.
    """
    if raw is None:
        return None
    if not is_state_binding(raw):
        return str(raw)
    if set(raw) - STATE_BINDING_KEYS or len(raw) != 1:
        raise OperationValidationError(
            "effect state binding must be exactly one of "
            "{'parameter': ...}, {'target_property': ...}, or {'value': ...}"
        )
    if _unsupplied_parameter(raw, run):
        return None
    value = _render_value(raw, run, context)
    if value is None:
        return None
    if not isinstance(value, str) or not value:
        raise OperationValidationError(
            f"effect state binding must resolve to a state name, got {value!r}"
        )
    return value


def record_operation_state_transition(
    session: Session,
    *,
    run: OntologyOperationRun,
    entity: Entity,
    object_state: OntologyObjectState,
    to_state: str,
    is_target: bool,
) -> None:
    """Move ``entity`` to ``to_state`` on behalf of ``run``, honoring terminal states.

    A state the entity type marks ``terminal`` is left only when the object is
    the run's target and the operation type names that state in
    ``allowed_source_states``, the same declaration that lets the operation run
    there at all. An operation with no source-state restriction may still run
    on a terminal object and write its properties; it cannot move it out.
    Re-affirming the current state is not a move and is always allowed.
    """
    locked = session.exec(
        tenant_filter(
            select(OntologyObjectState)
            .where(col(OntologyObjectState.id) == object_state.id)
            .with_for_update()
            .execution_options(populate_existing=True),
            OntologyObjectState,
            entity.tenant_id,
        )
    ).first()
    if locked is None:
        raise OperationValidationError("operational state became unavailable")
    from_state = locked.state
    if from_state != to_state and from_state in _terminal_states(session, entity):
        if not (is_target and from_state in _allowed_source_states(session, run)):
            raise OperationValidationError(
                f"{entity.entity_type} is in terminal state {from_state!r} and cannot move "
                f"to {to_state!r}: only an operation on this object whose "
                f"allowed_source_states names {from_state!r} may leave it"
            )
    actor_id = run.executed_by or run.approved_by or run.proposed_by
    record_state_transition(
        session,
        object_state=locked,
        entity=entity,
        to_state=to_state,
        actor_kind="operation",
        actor_id=actor_id,
        operation_run_id=run.id,
    )


def _terminal_states(session: Session, entity: Entity) -> set[str]:
    entity_type = active_entity_type_for_entity(session, entity)
    if entity_type is None:
        return set()
    return {
        str(pill["name"])
        for pill in state_pills_from_config(entity_type.operational_config)
        if pill["terminal"]
    }


def _allowed_source_states(session: Session, run: OntologyOperationRun) -> list[str]:
    operation_type = session.get(OntologyOperationTypeDefinition, run.operation_type_id)
    if operation_type is None:
        return []
    return [str(state) for state in operation_type.allowed_source_states or []]
