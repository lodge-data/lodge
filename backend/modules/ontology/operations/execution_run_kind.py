"""Shared durable-run declaration for worker-backed ontology operations."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from backend.core.runtime import InterruptedRunVerdict, RunKind
from backend.models.knowledge.ontology_operation_executions import (
    OPERATION_EXECUTION_STATUSES,
    OntologyOperationExecution,
)
from backend.modules.ontology.operations.agent_interruption import interrupted_agent_verdict


def _actor() -> Any:
    """The actor ``dispatch`` sends to and recovery reads pending offers of.

    Imported on use: the worker module imports back into this one.
    """

    from backend.workers.ontology_operations import run_ontology_operation_execution

    return run_ontology_operation_execution


def dispatch_operation_execution(
    *,
    run_id: uuid.UUID,
    project_branch_id: uuid.UUID | None = None,
) -> None:
    """Offer one durable execution row to the generic operation worker."""

    _actor().send_with_options(
        args=(str(run_id),),
        kwargs={"project_branch_id": str(project_branch_id) if project_branch_id else None},
        # The durable row restores the approver. The offering caller can be a
        # different executor, or the scheduler redispatching after a crash.
        access_principal=None,
    )


def _interrupted_operation_verdict(execution: Any) -> InterruptedRunVerdict | None:
    # A function sandbox cannot write project data, and its effects and
    # terminal status commit together under the lease fence.
    if execution.adapter == "rule_function":
        return InterruptedRunVerdict()
    return interrupted_agent_verdict(execution)


OPERATION_EXECUTION_RUN_KIND = RunKind(
    name="ontology_operation_execution",
    model=OntologyOperationExecution,
    statuses=OPERATION_EXECUTION_STATUSES,
    work_unit="stage",
    lease_ttl=timedelta(minutes=3),
    heartbeat_interval=timedelta(seconds=45),
    reclaim_grace=timedelta(minutes=3),
    stall_after=timedelta(minutes=8),
    queued_stall_after=timedelta(minutes=2),
    dispatch_ttl=timedelta(minutes=1),
    queued_grace=timedelta(seconds=5),
    max_duration=timedelta(hours=4),
    max_attempts=3,
    attempt_limit_field="attempt_limit",
    # Agent-task attempts get one try because their agent may change data;
    # the ledger says when a killed attempt provably did not.
    interrupted_run_verdict=_interrupted_operation_verdict,
    statement_timeout=timedelta(minutes=10),
    lock_timeout=timedelta(seconds=10),
    dispatch=dispatch_operation_execution,
    offer_actor=_actor,
)


__all__ = ["OPERATION_EXECUTION_RUN_KIND", "dispatch_operation_execution"]
