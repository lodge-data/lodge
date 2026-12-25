"""Cancellation coordination between operation runs and worker executions."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy.orm.attributes import set_committed_value
from sqlmodel import Session, col, select

from backend.models.knowledge.ontology_operation_executions import OntologyOperationExecution


def pending_cancellation_requests(session: Session, runs) -> dict[uuid.UUID, datetime]:
    """Read cancellation requests for runs the caller has already been allowed to see."""
    run_ids = [run.id for run in runs if run.status == "executing"]
    if not run_ids:
        return {}
    rows = session.exec(
        select(
            OntologyOperationExecution.operation_run_id,
            OntologyOperationExecution.cancel_requested_at,
        )
        .where(col(OntologyOperationExecution.operation_run_id).in_(run_ids))
        .where(col(OntologyOperationExecution.cancel_requested_at).is_not(None))
        .execution_options(include_all_project_branches=True)
    ).all()
    return {run_id: requested_at for run_id, requested_at in rows if requested_at is not None}


def mark_queued_rule_function_cancelled(session: Session, *, run) -> None:
    from backend.modules.ontology.operations.progress import record_operation_progress
    from backend.modules.ontology.operations.worker_dispatch import RULE_FUNCTION_ADAPTER

    execution = session.exec(
        select(OntologyOperationExecution).where(
            col(OntologyOperationExecution.operation_run_id) == run.id
        )
    ).first()
    if execution is not None and execution.adapter == RULE_FUNCTION_ADAPTER:
        record_operation_progress(
            session,
            run=run,
            operation_kind=RULE_FUNCTION_ADAPTER,
            stage="cancelled",
            status="cancelled",
        )


def request_running_rule_function_cancellation(
    session: Session,
    *,
    run,
    actor_id: uuid.UUID | None,
    requested_at: datetime,
    event_context: dict | None = None,
) -> bool:
    """Record cancellation without waiting for a function's operation-row lock."""
    from backend.modules.ontology.operations.worker_dispatch import RULE_FUNCTION_ADAPTER

    execution = session.exec(
        select(OntologyOperationExecution)
        .where(col(OntologyOperationExecution.operation_run_id) == run.id)
        .where(col(OntologyOperationExecution.adapter) == RULE_FUNCTION_ADAPTER)
        .with_for_update()
    ).first()
    if execution is None or execution.status not in {"running", "stalled"}:
        return False
    if execution.cancel_requested_at is None:
        execution.cancel_requested_at = requested_at
        execution.checkpoint = {
            **dict(execution.checkpoint or {}),
            "cancel_requested_by": str(actor_id) if actor_id else None,
            "cancel_event_context": dict(event_context or {}),
        }
        session.add(execution)
        session.flush()
    # This is a read-only reflection for the response; the durable request is
    # on the execution row until the worker rolls its work back and settles.
    set_committed_value(run, "cancel_requested_at", execution.cancel_requested_at)
    return True


def request_execution_cancellation(
    session: Session,
    *,
    operation_run_id: uuid.UUID,
    requested_at: datetime,
) -> bool:
    """Request worker cancellation; return True when no worker had claimed it."""
    execution = session.exec(
        select(OntologyOperationExecution)
        .where(col(OntologyOperationExecution.operation_run_id) == operation_run_id)
        .with_for_update()
    ).first()
    if execution is None:
        return False
    execution.cancel_requested_at = requested_at
    if execution.status == "queued":
        execution.status = "cancelled"
        execution.stage = "cancelled"
        execution.completed_at = requested_at
        execution.dispatch_expires_at = None
        session.add(execution)
        return True
    session.add(execution)
    return False


__all__ = ["request_execution_cancellation"]
