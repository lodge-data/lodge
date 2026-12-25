"""Worker-backed tasking of ontology entities through configured roles."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.modules.ontology.operations.effects_refs import (
    resolve_operation_entity_refs,
)
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.object_state import (
    current_state_for_entity,
    validate_entity_state,
)
from backend.modules.ontology.operations.progress import record_operation_progress
from backend.modules.ontology.operations.resource_task_lifecycle import (
    RESOURCE_TASK_PROGRESS_KIND,
    cancel_resource_task,
    finish_resource_task,
    transition_resource_task_target,
)
from backend.modules.ontology.operations.resource_task_reservations import (
    release_resource_role_reservations,
    reservation_owns_state,
    reserve_resource_roles,
)
from backend.modules.ontology.operations.resource_task_selection import (
    frozen_role_entity_ids,
    select_role_entities,
)


@dataclass(frozen=True)
class ResolvedRole:
    name: str
    entities: tuple[Entity, ...]
    selection: dict[str, Any] | None = None


def validate_driver_roles(
    config: dict[str, Any], *, driver: str, config_keys: tuple[str, ...]
) -> None:
    """Validate a driver's named inputs against the resource-task role contract."""

    for key in config_keys:
        if not isinstance(config.get(key), str) or not str(config[key]).strip():
            raise OperationValidationError(f"{driver} requires {key}")
    declared = {str(role.get("name")) for role in config.get("roles", []) if isinstance(role, dict)}
    selected = {str(config[key]) for key in config_keys}
    missing = sorted(selected - declared)
    if missing:
        raise OperationValidationError(f"{driver} references undefined roles: {missing}")
    if len(selected) != len(config_keys):
        raise OperationValidationError(f"{driver} selected roles must be distinct")


def single_driver_role(
    roles: dict[str, tuple[Entity, ...]],
    config: dict[str, Any],
    *,
    driver: str,
    config_key: str,
) -> Entity:
    role_name = str(config[config_key])
    entities = roles.get(role_name, ())
    if len(entities) != 1:
        raise OperationValidationError(
            f"{driver} role {role_name!r} must resolve exactly one entity"
        )
    return entities[0]


def resolve_resource_roles(
    session: Session,
    *,
    operation_type: OntologyOperationTypeDefinition,
    run: OntologyOperationRun,
) -> list[ResolvedRole]:
    """Resolve named roles and enforce their ontology state requirements."""
    target = session.get(Entity, run.target_entity_id)
    if target is None:
        raise OperationValidationError("resource task target is unavailable")
    roles = (operation_type.adapter_config or {}).get("roles")
    if not isinstance(roles, list) or not roles:
        raise OperationValidationError("resource task has no configured roles")

    resolved: list[ResolvedRole] = []
    for role in roles:
        name = str(role["name"])
        if role.get("selector") is not None:
            selected_entities, selection = select_role_entities(
                session,
                run=run,
                role=role,
                frozen_entity_ids=frozen_role_entity_ids(run, name),
            )
            resolved.append(
                ResolvedRole(name=name, entities=selected_entities, selection=selection)
            )
            continue
        entities = _resolve_refs(
            session,
            run=run,
            target=target,
            refs=role["entity_refs"],
        )
        allowed_states = tuple(str(value) for value in role.get("required_states", []))
        unavailable: list[str] = []
        for entity in entities:
            for state in allowed_states:
                validate_entity_state(session, entity, state)
            current_state = current_state_for_entity(session, entity)
            if current_state is None:
                unavailable.append(str(entity.id))
                continue
            if (
                allowed_states
                and current_state not in allowed_states
                and not reservation_owns_state(
                    session,
                    run=run,
                    role=role,
                    entity=entity,
                    state=current_state,
                )
            ):
                unavailable.append(entity.canonical_name)
        if unavailable:
            alternatives = _resolve_alternatives(
                session,
                run=run,
                target=target,
                refs=role.get("alternative_entity_refs", []),
            )
            suffix = (
                ". Grounded alternatives: "
                + ", ".join(entity.canonical_name for entity in alternatives)
                if alternatives
                else ""
            )
            raise OperationValidationError(
                f"Role {name!r} is unavailable: {', '.join(unavailable)}{suffix}"
            )
        resolved.append(ResolvedRole(name=name, entities=tuple(entities)))
    return resolved


def _resolve_refs(
    session: Session,
    *,
    run: OntologyOperationRun,
    target: Entity,
    refs: list[str],
) -> list[Entity]:
    entities: list[Entity] = []
    seen: set[uuid.UUID] = set()
    for ref in refs:
        for entity in resolve_operation_entity_refs(
            session,
            run=run,
            target=target,
            raw_ref=ref,
        ):
            if entity.id not in seen:
                seen.add(entity.id)
                entities.append(entity)
    if not entities:
        raise OperationValidationError("resource role resolved no entities")
    return entities


def _resolve_alternatives(
    session: Session,
    *,
    run: OntologyOperationRun,
    target: Entity,
    refs: Any,
) -> list[Entity]:
    if not refs:
        return []
    entities: list[Entity] = []
    seen: set[uuid.UUID] = set()
    for ref in refs:
        for entity in resolve_operation_entity_refs(
            session,
            run=run,
            target=target,
            raw_ref=ref,
        ):
            if entity.id not in seen:
                seen.add(entity.id)
                entities.append(entity)
    return entities


def enqueue_resource_task(
    session: Session,
    *,
    operation_type: OntologyOperationTypeDefinition,
    run: OntologyOperationRun,
    target: Entity,
) -> dict[str, Any]:
    roles = resolve_resource_roles(session, operation_type=operation_type, run=run)
    role_reservations = reserve_resource_roles(
        session,
        run=run,
        configured_roles=list((operation_type.adapter_config or {})["roles"]),
        resolved_roles={role.name: role.entities for role in roles},
    )
    record_operation_progress(
        session,
        run=run,
        operation_kind=RESOURCE_TASK_PROGRESS_KIND,
        stage="queued",
        detail=f"Queued {len(roles)} configured role{'s' if len(roles) != 1 else ''}",
    )
    session.flush()
    return {
        "adapter": "resource_task",
        "handed_off": True,
        "target_entity_id": str(target.id),
        "roles": _role_result(roles),
        "role_selections": _role_selection_result(roles),
        "role_reservations": role_reservations,
    }


def execute_resource_task(session: Session, *, run_id: uuid.UUID) -> None:
    from backend.modules.ontology.operations.run_execution import _emit_outcome
    from backend.modules.ontology.operations.run_lifecycle import _record_event
    from backend.modules.ontology.operations.run_scope import load_operation_run

    run = load_operation_run(session, run_id)
    if run is None or run.status != "executing":
        return
    operation_type = session.get(OntologyOperationTypeDefinition, run.operation_type_id)
    if operation_type is None:
        finish_resource_task(session, run, status="failed", detail="Operation type is unavailable")
        return
    target = session.get(Entity, run.target_entity_id)
    if target is None:
        finish_resource_task(session, run, status="failed", detail="Task target is unavailable")
        return
    try:
        roles = resolve_resource_roles(session, operation_type=operation_type, run=run)
        config = operation_type.adapter_config or {}
        session.refresh(run)
        if run.cancel_requested_at is not None:
            cancel_resource_task(
                session,
                run=run,
                target=target,
                state=config.get("target_cancelled_state"),
            )
            return
        transition_resource_task_target(
            session,
            run=run,
            target=target,
            state=config.get("target_executing_state"),
        )
        for stage, detail in (
            ("requirements", "Role requirements confirmed"),
            ("tasking", "Task order submitted"),
            ("acknowledged", "Assigned entities acknowledged the task order"),
        ):
            session.refresh(run)
            if run.cancel_requested_at is not None:
                cancel_resource_task(
                    session,
                    run=run,
                    target=target,
                    state=config.get("target_cancelled_state"),
                )
                return
            record_operation_progress(
                session,
                run=run,
                operation_kind=RESOURCE_TASK_PROGRESS_KIND,
                stage=stage,
                detail=detail,
            )
            session.flush()
        task_result: dict[str, Any] = {
            "roles": _role_result(roles),
            "role_selections": _role_selection_result(roles),
            "acknowledged": True,
        }
        if config.get("driver") == "spatial_simulation":
            from backend.modules.ontology.operations.resource_task_spatial import (
                SpatialSimulationCancelled,
                execute_spatial_simulation,
            )

            try:
                task_result["spatial_simulation"] = execute_spatial_simulation(
                    session,
                    run=run,
                    roles={role.name: role.entities for role in roles},
                    config=config,
                )
            except SpatialSimulationCancelled:
                run, _, target = _reload_task_after_rollback(session, run_id=run_id)
                cancel_resource_task(
                    session,
                    run=run,
                    target=target,
                    state=config.get("target_cancelled_state"),
                )
                return
        elif config.get("driver") == "spatial_candidate_selection":
            from backend.modules.ontology.operations.resource_task_spatial_selection import (
                execute_spatial_candidate_selection,
            )

            task_result["spatial_candidate_selection"] = execute_spatial_candidate_selection(
                session,
                run=run,
                roles={role.name: role.entities for role in roles},
                config=config,
            )
        elif config.get("driver") == "external_task":
            from backend.modules.ontology.operations.resource_task_external import (
                ExternalTaskCancelled,
                execute_external_task,
            )

            try:
                task_result["external_task"] = execute_external_task(
                    session,
                    run=run,
                    roles={role.name: role.entities for role in roles},
                    config=config,
                )
            except ExternalTaskCancelled:
                run, _, target = _reload_task_after_rollback(session, run_id=run_id)
                cancel_resource_task(
                    session,
                    run=run,
                    target=target,
                    state=config.get("target_cancelled_state"),
                )
                return
        session.refresh(run)
        if run.cancel_requested_at is not None:
            cancel_resource_task(
                session,
                run=run,
                target=target,
                state=config.get("target_cancelled_state"),
            )
            return
        from backend.modules.ontology.operations.effects import execute_effect_schema

        effect_result = execute_effect_schema(
            session,
            operation_type=operation_type,
            run=run,
            target=target,
        )
        transition_resource_task_target(
            session, run=run, target=target, state=config.get("target_succeeded_state")
        )
        task_result["role_reservation_release"] = release_resource_role_reservations(
            session,
            run=run,
            operation_config=config,
            outcome="succeeded",
        )
        run.result = {
            **dict(run.result or {}),
            "graph_effects": effect_result,
            "resource_task": task_result,
        }
        finish_resource_task(session, run, status="succeeded", detail="Task order acknowledged")
        _record_event(session, run, "succeeded", actor_id=run.executed_by, payload=run.result)
        _emit_outcome(session, run, "succeeded", actor_id=run.executed_by)
    except Exception as exc:  # noqa: BLE001 - persisted for the operator
        failure_detail = str(exc)
        run, operation_type, target = _reload_task_after_rollback(session, run_id=run_id)
        config = operation_type.adapter_config or {}
        reservation_release: dict[str, list[dict[str, Any]]] = {}
        try:
            reservation_release = release_resource_role_reservations(
                session,
                run=run,
                operation_config=config,
                outcome="failed",
            )
        except Exception as reservation_exc:  # noqa: BLE001 - persist both failures
            failure_detail += f"; role reservation release failed: {reservation_exc}"
        try:
            transition_resource_task_target(
                session, run=run, target=target, state=config.get("target_failed_state")
            )
        except Exception as state_exc:  # noqa: BLE001 - persist both failures
            failure_detail += f"; target failure-state transition failed: {state_exc}"
        run.result = {
            **dict(run.result or {}),
            "role_reservation_release": reservation_release,
        }
        finish_resource_task(session, run, status="failed", detail=failure_detail)
        _record_event(
            session,
            run,
            "failed",
            actor_id=run.executed_by,
            payload={"error": failure_detail},
        )
        _emit_outcome(
            session,
            run,
            "failed",
            actor_id=run.executed_by,
            error_kind=type(exc).__name__,
        )


def _reload_task_after_rollback(
    session: Session, *, run_id: uuid.UUID
) -> tuple[OntologyOperationRun, OntologyOperationTypeDefinition, Entity]:
    from backend.modules.ontology.operations.run_scope import load_operation_run

    session.rollback()
    run = load_operation_run(session, run_id)
    if run is None:
        raise OperationValidationError("resource task disappeared during rollback")
    operation_type = session.get(OntologyOperationTypeDefinition, run.operation_type_id)
    target = session.get(Entity, run.target_entity_id)
    if operation_type is None or target is None:
        raise OperationValidationError("resource task context disappeared during rollback")
    return run, operation_type, target


def _role_result(roles: list[ResolvedRole]) -> dict[str, list[str]]:
    return {role.name: [str(entity.id) for entity in role.entities] for role in roles}


def _role_selection_result(roles: list[ResolvedRole]) -> dict[str, dict[str, Any]]:
    return {role.name: role.selection for role in roles if role.selection is not None}


__all__ = ["enqueue_resource_task", "execute_resource_task", "resolve_resource_roles"]
