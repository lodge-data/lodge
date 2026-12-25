"""The request_revision review decision: send a pending run's target back."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.modules.ontology.operations.approver_policy import (
    RunApprover,
    check_run_decision,
)
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.object_state import (
    active_entity_type_for_entity,
    ensure_object_state,
    record_state_transition,
    state_names,
)
from backend.modules.ontology.operations.output_review import record_output_rejection
from backend.modules.ontology.operations.policy import (
    DECISION_REQUEST_REVISION,
    declared_revision_state,
    review_decisions,
)
from backend.modules.ontology.operations.run_lifecycle import (
    _emit_outcome_lazy,
    _load_pending_run_context,
    _record_event,
)
from backend.modules.ontology.operations.run_scope import in_recorded_scope as _in_recorded_scope


def request_operation_run_revision(
    session: Session,
    *,
    run: OntologyOperationRun,
    actor_id: uuid.UUID | None,
    caller_capabilities: frozenset[str] | None,
    event_context: dict[str, Any] | None = None,
    approver: RunApprover | None = None,
    automated_caller: str | None = None,
) -> OntologyOperationRun:
    """Send the target back for revision: move it to the operation's declared
    revision state and terminate the run (cancelled/superseded). The run is
    re-proposed after the revision is made. Only allowed when the operation
    declares ``request_revision`` among its review decisions.
    ``event_context`` is audit attribution, as in ``approve_operation_run``."""

    def _apply() -> OntologyOperationRun:
        operation_type, target = _load_pending_run_context(
            session,
            run,
            caller_capabilities=caller_capabilities,
            automated_caller=automated_caller,
        )
        if DECISION_REQUEST_REVISION not in review_decisions(operation_type):
            raise OperationValidationError("operation does not allow the request_revision decision")
        decision_audit = check_run_decision(
            session,
            operation_type=operation_type,
            run=run,
            approver=approver,
            decision=DECISION_REQUEST_REVISION,
        )
        revision = declared_revision_state(operation_type)
        entity_type = active_entity_type_for_entity(session, target)
        if entity_type is None or revision not in state_names(entity_type):
            raise OperationValidationError(
                f"revision_state {revision!r} is not a declared state on the target type"
            )
        object_state = ensure_object_state(
            session,
            target,
            actor_kind="operation",
            actor_id=actor_id,
            operation_run_id=run.id,
        )
        record_state_transition(
            session,
            object_state=object_state,
            entity=target,
            to_state=revision,
            actor_kind="operation",
            actor_id=actor_id,
            operation_run_id=run.id,
        )
        record_output_rejection(run, actor_id=actor_id)
        run.status = "cancelled"
        session.add(run)
        _record_event(
            session,
            run,
            "revision_requested",
            actor_id=actor_id,
            payload={**(event_context or {}), **decision_audit, "revision_state": revision},
        )
        # A revision request terminates the run as cancelled. Without this an
        # operation_outcome rule would see cancellations from one path and not
        # the other, which is the kind of gap that makes a lifecycle stall
        # with nothing to point at.
        _emit_outcome_lazy(session, run, "cancelled", actor_id=actor_id)
        return run

    return _in_recorded_scope(run, _apply, session=session)
