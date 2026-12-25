"""Reconcile forced execution outcomes into user-facing operation runs."""

from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import exists
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.branch_visibility import owned_by_clause
from backend.core.project_branches.runtime import active_project_branch_scopes
from backend.models.access.users import User
from backend.models.base import utcnow
from backend.models.knowledge.ontology_operation_executions import OntologyOperationExecution
from backend.models.knowledge.ontology_operations import OntologyOperationRun

_TERMINAL = ("succeeded", "failed", "cancelled")


def reconcile_operation_executions(session: Session, *, limit: int = 100) -> int:
    """Finalize abandoned cancellations and mirror forced terminal outcomes."""
    reconciled = 0
    for branch_id in active_project_branch_scopes(session):
        with selected_branch_scope(branch_id):
            reconciled += _reconcile_scope(
                session,
                branch_id=branch_id,
                limit=limit - reconciled,
            )
            session.commit()
            if reconciled >= limit:
                break
    return reconciled


def _reconcile_scope(
    session: Session,
    *,
    branch_id: uuid.UUID | None,
    limit: int,
) -> int:
    branch_clause = owned_by_clause(OntologyOperationExecution, branch_id)
    rows = list(
        session.exec(
            select(OntologyOperationExecution)
            .join(
                OntologyOperationRun,
                col(OntologyOperationRun.id) == col(OntologyOperationExecution.operation_run_id),
            )
            .where(branch_clause)
            .where(col(OntologyOperationRun.status) == "executing")
            .where(
                col(OntologyOperationExecution.status).in_(_TERMINAL)
                | col(OntologyOperationExecution.cancel_requested_at).is_not(None)
                | (
                    (col(OntologyOperationExecution.adapter) == "rule_function")
                    & (col(OntologyOperationExecution.status) == "queued")
                    & ~exists().where(
                        col(User.id) == col(OntologyOperationRun.executed_by),
                        col(User.is_active).is_(True),
                    )
                )
            )
            .order_by(col(OntologyOperationExecution.created_at))
            .with_for_update(skip_locked=True)
            .limit(limit)
        ).all()
    )
    reconciled = 0
    now = utcnow()
    for execution in rows:
        run = session.get(OntologyOperationRun, execution.operation_run_id)
        if run is None or run.status != "executing":
            continue
        if (
            execution.adapter == "rule_function"
            and execution.status == "queued"
            and execution.cancel_requested_at is None
        ):
            execution.status = "failed"
            execution.stage = "failed"
            execution.error = "Reassign this operation to an active project member"
            execution.completed_at = now
            execution.dispatch_expires_at = None
            session.add(execution)
            _mirror_terminal(session, run=run, execution=execution)
            reconciled += 1
            continue
        if execution.status not in _TERMINAL:
            lease_dead = (
                execution.status == "queued"
                or execution.lease_expires_at is None
                or execution.lease_expires_at < now - timedelta(minutes=3)
            )
            if not lease_dead:
                continue
            execution.status = "cancelled"
            execution.stage = "cancelled"
            execution.completed_at = now
            execution.lease_token = None
            execution.lease_expires_at = None
            session.add(execution)
        _mirror_terminal(session, run=run, execution=execution)
        reconciled += 1
    return reconciled


def _mirror_terminal(
    session: Session,
    *,
    run: OntologyOperationRun,
    execution: OntologyOperationExecution,
) -> None:
    from backend.modules.ontology.operations.resource_task_reservations import (
        release_terminal_resource_task_reservations,
    )
    from backend.modules.ontology.operations.run_execution import _emit_outcome
    from backend.modules.ontology.operations.run_lifecycle import _record_event

    release_terminal_resource_task_reservations(
        session,
        run=run,
        outcome=execution.status,
    )

    actor_id = run.executed_by
    if execution.adapter == "rule_function" and execution.status == "cancelled":
        run.cancel_requested_at = execution.cancel_requested_at
        actor = (execution.checkpoint or {}).get("cancel_requested_by")
        actor_id = uuid.UUID(actor) if actor else None
    run.status = execution.status
    run.error = execution.error if execution.status == "failed" else None
    if execution.adapter == "rule_function" and execution.status == "failed":
        from backend.modules.ontology.operations.rule_function_worker import (
            record_rule_function_failure,
        )

        record_rule_function_failure(session, run=run)
    if execution.status == "succeeded":
        run.executed_at = execution.completed_at or utcnow()
    session.add(run)
    payload = {"error": execution.error} if execution.status == "failed" else run.result
    if execution.adapter == "rule_function" and execution.status == "cancelled":
        payload = dict((execution.checkpoint or {}).get("cancel_event_context") or {})
    _record_event(
        session,
        run,
        execution.status,
        actor_id=actor_id,
        payload=payload,
    )
    _emit_outcome(
        session,
        run,
        execution.status,
        actor_id=actor_id,
        error_kind=("OperationExecutionRecovery" if execution.status == "failed" else None),
    )
    if execution.adapter == "rule_function":
        from backend.modules.ontology.operations.progress import record_operation_progress

        record_operation_progress(
            session,
            run=run,
            operation_kind="rule_function",
            stage=execution.status,
            status="completed" if execution.status == "succeeded" else execution.status,
        )


__all__ = ["reconcile_operation_executions"]
