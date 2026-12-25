"""Transactional operational-state reservations for resource-task roles."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyObjectState,
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.merged_object_state import (
    effective_state_rows,
    state_owner,
)
from backend.modules.ontology.operations.object_state import (
    ensure_object_state,
    record_state_transition,
    validate_entity_state,
)

_RESERVATION_KEYS = frozenset({"state", "on_success", "on_failure", "on_cancel"})
_TERMINAL_STATE_KEY = {
    "succeeded": "on_success",
    "failed": "on_failure",
    "cancelled": "on_cancel",
}


def validate_role_reservation(role: dict[str, Any]) -> None:
    reservation = role.get("reservation")
    if reservation is None:
        return
    if not isinstance(reservation, dict):
        raise OperationValidationError("resource_task role reservation must be an object")
    unknown = sorted(set(reservation) - _RESERVATION_KEYS)
    if unknown:
        raise OperationValidationError(
            f"resource_task role reservation has unsupported fields: {', '.join(unknown)}"
        )
    for key in _RESERVATION_KEYS:
        value = reservation.get(key)
        if not isinstance(value, str) or not value.strip():
            raise OperationValidationError(
                f"resource_task role reservation requires a non-empty {key} state"
            )
    reserved_state = reservation["state"]
    matching_terminal = sorted(
        key for key in _TERMINAL_STATE_KEY.values() if reservation[key] == reserved_state
    )
    if matching_terminal:
        raise OperationValidationError(
            "resource_task role reservation state must differ from every terminal state"
        )
    required_states = role.get("required_states")
    if not isinstance(required_states, list) or not required_states:
        raise OperationValidationError("resource_task role reservation requires required_states")
    if reserved_state in required_states:
        raise OperationValidationError(
            "resource_task role reservation state must differ from required_states"
        )


def reservation_owns_state(
    session: Session,
    *,
    run: OntologyOperationRun,
    role: dict[str, Any],
    entity: Entity,
    state: str,
) -> bool:
    reservation = role.get("reservation")
    if not isinstance(reservation, dict) or state != reservation.get("state"):
        return False
    object_state = _state_row(session, entity)
    return bool(
        object_state is not None
        and object_state.state == state
        and object_state.updated_by_operation_run_id == run.id
    )


def reserve_resource_roles(
    session: Session,
    *,
    run: OntologyOperationRun,
    configured_roles: list[dict[str, Any]],
    resolved_roles: dict[str, tuple[Entity, ...]],
) -> dict[str, list[dict[str, Any]]]:
    """Atomically reserve configured exclusive actors in deterministic order."""

    work: list[tuple[str, dict[str, Any], Entity]] = []
    for role in configured_roles:
        reservation = role.get("reservation")
        if not isinstance(reservation, dict):
            continue
        for entity in resolved_roles[str(role["name"])]:
            work.append((str(role["name"]), role, entity))
    work.sort(key=lambda item: str(item[2].id))
    seen_ids: set[uuid.UUID] = set()
    for _role_name, _role, entity in work:
        if entity.id in seen_ids:
            raise OperationValidationError(
                "resource_task cannot reserve the same entity through multiple roles"
            )
        seen_ids.add(entity.id)
    audit: dict[str, list[dict[str, Any]]] = {}
    for role_name, role, entity in work:
        reservation = role["reservation"]
        reserved_state = str(reservation["state"])
        for state_key in _RESERVATION_KEYS:
            validate_entity_state(session, entity, str(reservation[state_key]))
        object_state = ensure_object_state(
            session,
            entity,
            actor_kind="operation",
            actor_id=run.executed_by,
            operation_run_id=run.id,
        )
        required_states = {str(value) for value in role.get("required_states", [])}
        if not required_states:
            raise OperationValidationError(
                f"Role {role_name!r} reservation requires required_states"
            )
        if reserved_state in required_states:
            raise OperationValidationError(
                f"Role {role_name!r} reservation state must differ from required_states"
            )
        if (
            object_state.state == reserved_state
            and object_state.updated_by_operation_run_id == run.id
        ):
            from_state = object_state.previous_state or object_state.state
        else:
            if required_states and object_state.state not in required_states:
                raise OperationValidationError(
                    f"Role {role_name!r} entity {entity.canonical_name!r} cannot be reserved "
                    f"from state {object_state.state!r}"
                )
            from_state = object_state.state
            record_state_transition(
                session,
                object_state=object_state,
                entity=entity,
                to_state=reserved_state,
                actor_kind="operation",
                actor_id=run.executed_by,
                operation_run_id=run.id,
            )
        audit.setdefault(role_name, []).append(
            {
                "entity_id": str(entity.id),
                "from_state": from_state,
                "reserved_state": reserved_state,
                "status": "reserved",
            }
        )
    return audit


def release_resource_role_reservations(
    session: Session,
    *,
    run: OntologyOperationRun,
    operation_config: dict[str, Any],
    outcome: str,
) -> dict[str, list[dict[str, Any]]]:
    """Release reservations still owned by this run; never clobber newer state."""

    terminal_key = _TERMINAL_STATE_KEY.get(outcome)
    if terminal_key is None:
        raise OperationValidationError(f"unknown resource reservation outcome {outcome!r}")
    role_ids = _recorded_role_ids(run)
    audit: dict[str, list[dict[str, Any]]] = {}
    work: list[tuple[str, dict[str, Any], uuid.UUID]] = []
    for role in operation_config.get("roles", []):
        reservation = role.get("reservation") if isinstance(role, dict) else None
        if not isinstance(reservation, dict):
            continue
        role_name = str(role["name"])
        for entity_id in role_ids.get(role_name, ()):
            work.append((role_name, reservation, entity_id))
    work.sort(key=lambda item: str(item[2]))
    for role_name, reservation, entity_id in work:
        entity = session.get(Entity, entity_id)
        if (
            entity is None
            or entity.project_id != run.project_id
            or entity.tenant_id != run.tenant_id
        ):
            raise OperationValidationError(
                f"Role {role_name!r} reserved entity is unavailable during {outcome} cleanup"
            )
        object_state = ensure_object_state(session, entity)
        owned = (
            object_state.state == reservation["state"]
            and object_state.updated_by_operation_run_id == run.id
        )
        released_state = str(reservation[terminal_key])
        validate_entity_state(session, entity, released_state)
        if owned:
            record_state_transition(
                session,
                object_state=object_state,
                entity=entity,
                to_state=released_state,
                actor_kind="operation",
                actor_id=run.executed_by,
                operation_run_id=run.id,
            )
        audit.setdefault(role_name, []).append(
            {
                "entity_id": str(entity.id),
                "reserved_state": str(reservation["state"]),
                "released_state": released_state if owned else None,
                "status": "released" if owned else "ownership_changed",
            }
        )
    return audit


def release_terminal_resource_task_reservations(
    session: Session,
    *,
    run: OntologyOperationRun,
    outcome: str,
) -> dict[str, list[dict[str, Any]]]:
    """Release reservations from generic worker failure/reconciliation paths."""

    operation_type = session.get(OntologyOperationTypeDefinition, run.operation_type_id)
    if operation_type is None or operation_type.execution_adapter != "resource_task":
        return {}
    release = release_resource_role_reservations(
        session,
        run=run,
        operation_config=operation_type.adapter_config or {},
        outcome=outcome,
    )
    if release:
        run.result = {**dict(run.result or {}), "role_reservation_release": release}
        session.add(run)
    return release


def _recorded_role_ids(run: OntologyOperationRun) -> dict[str, tuple[uuid.UUID, ...]]:
    result = dict(run.result or {})
    resource_result = dict(result.get("resource_task") or {})
    roles = resource_result.get("roles") or result.get("roles") or {}
    if not isinstance(roles, dict):
        raise OperationValidationError("resource task has invalid recorded role assignments")
    parsed: dict[str, tuple[uuid.UUID, ...]] = {}
    try:
        for role_name, values in roles.items():
            if not isinstance(values, list):
                raise ValueError
            parsed[str(role_name)] = tuple(uuid.UUID(str(value)) for value in values)
    except (TypeError, ValueError) as exc:
        raise OperationValidationError(
            "resource task has invalid recorded role assignments"
        ) from exc
    return parsed


def _state_row(session: Session, entity: Entity) -> OntologyObjectState | None:
    """The row the entity is in: its own, else the merged member's it inherits."""
    owner = state_owner(session, entity)
    return effective_state_rows(
        session, project_id=owner.project_id, tenant_id=owner.tenant_id, entity_ids=[owner.id]
    ).get(owner.id)


__all__ = [
    "release_resource_role_reservations",
    "release_terminal_resource_task_reservations",
    "reservation_owns_state",
    "reserve_resource_roles",
    "validate_role_reservation",
]
