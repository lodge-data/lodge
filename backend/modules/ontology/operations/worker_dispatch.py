"""Transactional outbox and low-latency dispatch for operation workers.

The database execution row is authoritative. The after-commit offer only
avoids waiting for the scheduler's recovery tick; a broker outage cannot lose
the work because the shared run-recovery sweep redispatches queued rows.
"""

from __future__ import annotations

import logging
import uuid
from datetime import timedelta

from sqlalchemy import event
from sqlalchemy.orm import Session as OrmSession
from sqlalchemy.orm import SessionTransaction
from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.knowledge.ontology_operation_executions import OntologyOperationExecution
from backend.models.knowledge.ontology_operations import WORKER_BACKED_OPERATION_ADAPTERS

logger = logging.getLogger(__name__)
_PENDING_KEY = "lodge_pending_ontology_operation_executions"
_SAVEPOINTS_KEY = "lodge_operation_execution_savepoints"
RULE_FUNCTION_ADAPTER = "rule_function"
_NON_REPLAYABLE_ADAPTERS = frozenset(
    {"agent_task", "model_inference", "resource_task", RULE_FUNCTION_ADAPTER}
)


def schedule_operation_worker(
    session: Session,
    *,
    adapter: str,
    run_id: uuid.UUID,
    project_branch_id: uuid.UUID | None,
) -> OntologyOperationExecution:
    """Persist exactly one worker execution in the operation transaction."""
    if adapter not in WORKER_BACKED_OPERATION_ADAPTERS and adapter != RULE_FUNCTION_ADAPTER:
        raise ValueError(f"adapter {adapter!r} is not worker-backed")
    import backend.workers.ontology_operations  # noqa: F401

    execution = session.exec(
        select(OntologyOperationExecution).where(
            col(OntologyOperationExecution.operation_run_id) == run_id
        )
    ).first()
    if execution is None:
        from backend.models.knowledge.ontology_operations import OntologyOperationRun

        operation_run = session.get(OntologyOperationRun, run_id)
        if operation_run is None:
            raise ValueError(f"operation run {run_id} is unavailable")
        execution = OntologyOperationExecution(
            tenant_id=operation_run.tenant_id,
            project_id=operation_run.project_id,
            operation_run_id=operation_run.id,
            adapter=adapter,
            status="queued",
            stage="queued",
            deadline_at=utcnow() + timedelta(hours=4),
            attempt_limit=1 if adapter in _NON_REPLAYABLE_ADAPTERS else 3,
            project_branch_id=project_branch_id,
        )
        session.add(execution)
        session.flush()
    elif execution.adapter != adapter:
        raise ValueError(
            f"operation run {run_id} is already bound to adapter {execution.adapter!r}"
        )

    pending: set[tuple[uuid.UUID, uuid.UUID | None]] = session.info.setdefault(_PENDING_KEY, set())
    pending.add((execution.id, project_branch_id))
    return execution


@event.listens_for(OrmSession, "after_commit")
def _offer_operation_executions(session: OrmSession) -> None:
    if session.in_nested_transaction():
        return
    pending = session.info.pop(_PENDING_KEY, set())
    for execution_id, branch_id in pending:
        try:
            from backend.modules.ontology.operations.execution_run_kind import (
                dispatch_operation_execution,
            )

            dispatch_operation_execution(
                run_id=execution_id,
                project_branch_id=branch_id,
            )
        except Exception:
            logger.exception(
                "Could not offer ontology operation execution %s; durable recovery will retry",
                execution_id,
            )


@event.listens_for(OrmSession, "after_rollback")
def _discard_operation_executions(session: OrmSession) -> None:
    nested = session.get_nested_transaction()
    if nested is None:
        session.info.pop(_PENDING_KEY, None)
    else:
        session.info[_PENDING_KEY] = session.info.get(_SAVEPOINTS_KEY, {}).get(nested, set()).copy()


@event.listens_for(OrmSession, "after_transaction_create")
def _remember_savepoint(session: OrmSession, transaction: SessionTransaction) -> None:
    if transaction.nested:
        session.info.setdefault(_SAVEPOINTS_KEY, {})[transaction] = session.info.get(
            _PENDING_KEY, set()
        ).copy()


@event.listens_for(OrmSession, "after_transaction_end")
def _forget_transaction(session: OrmSession, transaction: SessionTransaction) -> None:
    if transaction.parent is None:
        session.info.pop(_PENDING_KEY, None)
        session.info.pop(_SAVEPOINTS_KEY, None)
    else:
        session.info.get(_SAVEPOINTS_KEY, {}).pop(transaction, None)


__all__ = ["schedule_operation_worker"]
