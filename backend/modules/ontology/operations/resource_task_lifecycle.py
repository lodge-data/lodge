"""Terminal lifecycle transitions for worker-backed resource tasks."""

from __future__ import annotations

from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.object_state import (
    ensure_object_state,
    record_state_transition,
    validate_entity_state,
)
from backend.modules.ontology.operations.progress import record_operation_progress
from backend.modules.ontology.operations.resource_task_reservations import (
    release_resource_role_reservations,
)

RESOURCE_TASK_PROGRESS_KIND = "ontology_resource_task"


def cancel_resource_task(
    session: Session,
    *,
    run: OntologyOperationRun,
    target: Entity,
    state: object,
) -> None:
    from backend.modules.ontology.operations.run_execution import _emit_outcome
    from backend.modules.ontology.operations.run_lifecycle import _record_event

    operation_type = session.get(OntologyOperationTypeDefinition, run.operation_type_id)
    if operation_type is None:
        raise OperationValidationError("resource task operation type is unavailable")
    release = release_resource_role_reservations(
        session,
        run=run,
        operation_config=operation_type.adapter_config or {},
        outcome="cancelled",
    )
    run.result = {**dict(run.result or {}), "role_reservation_release": release}
    transition_resource_task_target(session, run=run, target=target, state=state)
    finish_resource_task(session, run, status="cancelled", detail="Task cancelled")
    _record_event(session, run, "cancelled", actor_id=run.executed_by)
    _emit_outcome(session, run, "cancelled", actor_id=run.executed_by)


def transition_resource_task_target(
    session: Session,
    *,
    run: OntologyOperationRun,
    target: Entity,
    state: object,
) -> None:
    if state is None:
        return
    if not isinstance(state, str) or not state.strip():
        raise OperationValidationError("resource task state must be a non-empty state name")
    validate_entity_state(session, target, state)
    object_state = ensure_object_state(
        session,
        target,
        actor_kind="operation",
        actor_id=run.executed_by,
        operation_run_id=run.id,
    )
    record_state_transition(
        session,
        object_state=object_state,
        entity=target,
        to_state=state,
        actor_kind="operation",
        actor_id=run.executed_by,
        operation_run_id=run.id,
    )


def finish_resource_task(
    session: Session,
    run: OntologyOperationRun,
    *,
    status: str,
    detail: str,
) -> None:
    run.status = status
    run.error = detail if status == "failed" else None
    if status == "succeeded":
        run.executed_at = utcnow()
    session.add(run)
    record_operation_progress(
        session,
        run=run,
        operation_kind=RESOURCE_TASK_PROGRESS_KIND,
        stage=status,
        detail=detail,
        status="completed" if status == "succeeded" else status,
    )


__all__ = [
    "RESOURCE_TASK_PROGRESS_KIND",
    "cancel_resource_task",
    "finish_resource_task",
    "transition_resource_task_target",
]
