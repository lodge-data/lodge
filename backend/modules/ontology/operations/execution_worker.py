"""Claim, lease, execute, and terminalize one worker-backed operation."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager

from sqlalchemy import func, text, update
from sqlmodel import Session, col, select

from backend.config import settings
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import owner_of
from backend.core.runtime import (
    FAILURE_ERROR,
    FAILURE_INTERRUPTED,
    Claimed,
    apply_run_timeouts,
    cancel_run,
    claim_run,
    complete_run,
    fail_run,
    interruption_handoff_recorder,
    lock_run_for_commit,
    refuse_claim,
)
from backend.models.base import utcnow
from backend.models.knowledge.ontology_operation_executions import OntologyOperationExecution
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.modules.ontology.operations.agent_interruption import (
    AGENT_TASK_ADAPTER,
    open_agent_ledger,
)
from backend.modules.ontology.operations.execution_run_kind import (
    OPERATION_EXECUTION_RUN_KIND,
)

logger = logging.getLogger(__name__)
#: Where the worker's part ends. ``pending_output_review`` is the end of it for
#: an agent whose output waits for a reviewer: the agent finished, and the
#: reviewer's decision applies the effects in its own request.
_TERMINAL = frozenset({"succeeded", "failed", "cancelled", "pending_output_review"})


#: The claim refusal an execution records while its project holds its share.
BLOCKED_PROJECT_SLOTS = "waiting for a worker slot; this project's other operations hold its share"


def claim_operation_execution(
    session: Session,
    *,
    execution_id: uuid.UUID,
):
    """Claim a queued execution and return its fenced lease result.

    One queue serves every project in FIFO order, so a project that queued
    hundreds of agent runs held every worker slot for hours while a single
    receipt from another project waited behind them. A project may hold only
    its share of slots; past it the claim is refused, the row stays queued
    with the reason, and recovery offers it again once a slot frees.
    """
    execution = session.get(OntologyOperationExecution, execution_id)
    if execution is not None:
        # Serializes the count-then-claim across worker processes, as
        # materialization admission does, so two claims cannot both see room.
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
            {"lock_key": f"operation-execution:project:{execution.project_id}"},
        )
        live = session.exec(
            select(func.count())
            .select_from(OntologyOperationExecution)
            .where(OntologyOperationExecution.project_id == execution.project_id)
            .where(OntologyOperationExecution.id != execution_id)
            .where(
                col(OntologyOperationExecution.status).in_(
                    OPERATION_EXECUTION_RUN_KIND.statuses.claimed
                )
            )
            .where(col(OntologyOperationExecution.lease_expires_at) >= utcnow())
        ).one()
        if live >= settings.operation_project_worker_slots:
            return refuse_claim(
                session, OPERATION_EXECUTION_RUN_KIND, execution_id, BLOCKED_PROJECT_SLOTS
            )
    claim = claim_run(session, OPERATION_EXECUTION_RUN_KIND, execution_id)
    if (
        isinstance(claim, Claimed)
        and execution is not None
        and execution.adapter == AGENT_TASK_ADAPTER
    ):
        # Counted with the claim, so an attempt killed before its agent says
        # anything still reads as a claim that changed nothing.
        open_agent_ledger(session, execution_id=execution_id)
    if (
        isinstance(claim, Claimed)
        and execution is not None
        and execution.adapter == "rule_function"
    ):
        from backend.modules.ontology.operations.progress import record_operation_progress

        run = session.get(OntologyOperationRun, execution.operation_run_id)
        if run is not None:
            record_operation_progress(
                session, run=run, operation_kind="rule_function", stage="running", status="running"
            )
    return claim


def offer_next_waiting_execution(session: Session, *, execution_id: uuid.UUID) -> uuid.UUID | None:
    """Hand the slot ``execution_id`` just freed to its project's oldest queued run.

    A refused execution was left for the recovery sweep, which re-offers the
    oldest queued rows first across every project. Behind another project's
    backlog of hundreds it was never reached, so a receipt waited long after
    its own project had room. Offering a row whose first message is still in
    flight is harmless: a claim refuses a live lease.
    """
    finished = session.get(OntologyOperationExecution, execution_id)
    if finished is None:
        return None
    waiting = session.exec(
        select(OntologyOperationExecution)
        .where(OntologyOperationExecution.project_id == finished.project_id)
        .where(
            col(OntologyOperationExecution.status).in_(OPERATION_EXECUTION_RUN_KIND.statuses.queued)
        )
        .order_by(col(OntologyOperationExecution.created_at), col(OntologyOperationExecution.id))
        .limit(1)
    ).first()
    if waiting is None:
        return None
    OPERATION_EXECUTION_RUN_KIND.dispatch(
        run_id=waiting.id, project_branch_id=waiting.project_branch_id
    )
    return waiting.id


def execute_claimed_operation(
    session: Session,
    *,
    execution_id: uuid.UUID,
    lease_token: uuid.UUID,
    lease_check: Callable[[], None],
    prepare_terminalization: Callable[[], None],
) -> None:
    """Run the configured adapter and atomically mirror its terminal state."""
    apply_run_timeouts(session, OPERATION_EXECUTION_RUN_KIND)
    execution = session.get(OntologyOperationExecution, execution_id)
    if execution is None:
        return
    run = session.get(OntologyOperationRun, execution.operation_run_id)
    if run is None:
        raise RuntimeError("operation run disappeared while its execution was active")
    branch_id = current_project_branch_id()
    if owner_of(run, session) != branch_id or owner_of(execution, session) != branch_id:
        raise RuntimeError("operation run is outside the active project branch")

    if execution.adapter == "rule_function":
        from backend.modules.ontology.operations.rule_function_worker import (
            execute_claimed_rule_function,
            finish_cancelled_rule_function,
        )

        if execution.cancel_requested_at is not None:
            prepare_terminalization()
            finish_cancelled_rule_function(
                session, execution_id=execution_id, lease_token=lease_token
            )
            return
        execute_claimed_rule_function(
            session,
            execution_id=execution_id,
            run_id=run.id,
            lease_token=lease_token,
            lease_check=lease_check,
            prepare_terminalization=prepare_terminalization,
        )
        return

    executor = _executor(execution.adapter)
    from backend.core.connectors.security.requirements import ConnectionRequired
    from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
    from backend.modules.ontology.operations.connections import check_operation_connection
    from backend.modules.ontology.operations.progress import record_operation_progress
    from backend.modules.ontology.operations.run_lifecycle import _record_event

    operation_type = session.get(OntologyOperationTypeDefinition, run.operation_type_id)
    if operation_type is None:
        raise RuntimeError("Operation type is unavailable")
    try:
        check_operation_connection(
            session, operation_type=operation_type, run=run, actor_id=run.executed_by
        )
    except ConnectionRequired as exc:
        # Nothing was dispatched. Terminalize the queue item so recovery cannot
        # replay it; the preserved proposal can be inspected and re-proposed.
        run.status = "failed"
        run.error = "Needs connection. Connect an authorized account before running this action."
        run.result = {**(run.result or {}), "connection_required": exc.detail}
        session.add(run)
        _record_event(
            session,
            run,
            "failed",
            actor_id=run.executed_by,
            payload={"connection_required": exc.detail},
        )
        record_operation_progress(
            session,
            run=run,
            operation_kind=execution.adapter,
            stage="needs_connection",
            status="failed",
            detail=run.error,
        )
        session.flush()
    else:
        executor(session, run_id=run.id)
    lease_check()
    prepare_terminalization()
    lock_run_for_commit(
        session,
        OPERATION_EXECUTION_RUN_KIND,
        execution.id,
        lease_token,
    )
    session.refresh(execution)
    session.refresh(run)
    if run.status not in _TERMINAL:
        raise RuntimeError(
            f"worker adapter {execution.adapter!r} returned with operation status {run.status!r}"
        )

    terminal_values = {
        "stage": run.status,
        "checkpoint": {
            **dict(execution.checkpoint or {}),
            "operation_status": run.status,
        },
    }
    if run.status == "failed":
        fail_run(
            session,
            OPERATION_EXECUTION_RUN_KIND,
            execution.id,
            lease_token=lease_token,
            status="failed",
            error=run.error or "operation worker failed",
            failure_kind=FAILURE_ERROR,
            values=terminal_values,
        )
    elif run.status == "cancelled":
        cancel_run(
            session,
            OPERATION_EXECUTION_RUN_KIND,
            execution.id,
            lease_token=lease_token,
            status="cancelled",
            values=terminal_values,
        )
    else:
        complete_run(
            session,
            OPERATION_EXECUTION_RUN_KIND,
            execution.id,
            lease_token=lease_token,
            status="succeeded",
            values=terminal_values,
        )
    _record_adapter_terminal_progress(session, execution=execution, run=run)
    session.commit()


def record_execution_failure(
    session: Session,
    *,
    execution_id: uuid.UUID,
    lease_token: uuid.UUID,
    message: str,
    failure_kind: str = FAILURE_ERROR,
) -> None:
    """Fail the technical execution and user-facing operation together."""
    execution = session.exec(
        select(OntologyOperationExecution)
        .where(OntologyOperationExecution.id == execution_id)
        .with_for_update()
    ).first()
    if execution is None:
        return
    if execution.adapter == "rule_function" and execution.cancel_requested_at is not None:
        from backend.modules.ontology.operations.rule_function_worker import (
            finish_cancelled_rule_function,
        )

        finish_cancelled_rule_function(session, execution_id=execution_id, lease_token=lease_token)
        return
    fail_run(
        session,
        OPERATION_EXECUTION_RUN_KIND,
        execution.id,
        lease_token=lease_token,
        error=message,
        failure_kind=failure_kind,
        values={"stage": "failed"},
    )
    run = session.get(OntologyOperationRun, execution.operation_run_id)
    if run is not None and run.status == "executing":
        from backend.modules.ontology.operations.resource_task_reservations import (
            release_terminal_resource_task_reservations,
        )
        from backend.modules.ontology.operations.run_execution import _emit_outcome
        from backend.modules.ontology.operations.run_lifecycle import _record_event

        release_terminal_resource_task_reservations(
            session,
            run=run,
            outcome="failed",
        )

        session.execute(
            update(OntologyOperationRun)
            .where(col(OntologyOperationRun.id) == run.id)
            .where(col(OntologyOperationRun.status) == "executing")
            .values(status="failed", error=message),
            execution_options={"synchronize_session": False},
        )
        session.refresh(run)
        if execution.adapter == "rule_function":
            from backend.modules.ontology.operations.rule_function_worker import (
                record_rule_function_failure,
            )

            record_rule_function_failure(session, run=run)
        _record_event(
            session,
            run,
            "failed",
            actor_id=run.executed_by,
            payload={"error": message},
        )
        _emit_outcome(
            session,
            run,
            "failed",
            actor_id=run.executed_by,
            error_kind="OperationWorkerError",
        )
    if run is not None:
        _record_adapter_terminal_progress(session, execution=execution, run=run)
    session.commit()


def record_execution_interruption(
    session_factory: Callable[[], AbstractContextManager[Session]],
    *,
    execution_id: uuid.UUID,
    lease_token: uuid.UUID,
    message: str,
) -> None:
    """Settle an execution whose worker is being interrupted out of it.

    The ruling recovery applies to a worker that died without this chance
    (the kind's ``interrupted_run_verdict``): an attempt shown to have changed
    nothing goes back to the queue through the shared interruption handoff,
    and recovery offers it again at once. Any other attempt fails, with the
    verdict's reason when there is one.
    """
    with session_factory() as session:
        # Reloaded: the agent's change records commit in their own sessions.
        execution = session.get(OntologyOperationExecution, execution_id, populate_existing=True)
        if execution is None:
            return
        judge = OPERATION_EXECUTION_RUN_KIND.interrupted_run_verdict
        verdict = judge(execution) if judge is not None else None
        if verdict is None or not verdict.replay:
            record_execution_failure(
                session,
                execution_id=execution_id,
                lease_token=lease_token,
                message=(verdict.error if verdict is not None else None) or message,
                failure_kind=FAILURE_INTERRUPTED,
            )
            return
    interruption_handoff_recorder(
        session_factory, OPERATION_EXECUTION_RUN_KIND, label="ontology operation execution"
    )(run_id=execution_id, lease_token=lease_token, message=message)


def _record_adapter_terminal_progress(
    session: Session,
    *,
    execution: OntologyOperationExecution,
    run: OntologyOperationRun,
) -> None:
    """Commit adapter progress with the domain and technical terminal state."""
    if execution.adapter == "rule_function":
        from backend.modules.ontology.operations.progress import record_operation_progress

        record_operation_progress(
            session, run=run, operation_kind="rule_function", stage=run.status, status=run.status
        )
        return
    if execution.adapter != "observation_identity_correction":
        return
    from backend.modules.ontology.operations.observation_identity_correction import (
        record_observation_identity_correction_terminal_progress,
    )

    record_observation_identity_correction_terminal_progress(session, run=run)


def _executor(adapter: str):
    if adapter == "agent_task":
        from backend.modules.ontology.operations.agent_execution import (
            execute_operation_agent_task,
        )

        return execute_operation_agent_task
    if adapter == "model_inference":
        from backend.modules.ontology.operations.model_inference import (
            execute_model_inference,
        )

        return execute_model_inference
    if adapter == "media_comparison":
        from backend.modules.ontology.operations.media_comparison import (
            execute_media_comparison,
        )

        return execute_media_comparison
    if adapter == "observation_identity_correction":
        from backend.modules.ontology.operations.observation_identity_correction import (
            execute_observation_identity_correction,
        )

        return execute_observation_identity_correction
    if adapter == "resource_task":
        from backend.modules.ontology.operations.resource_task import execute_resource_task

        return execute_resource_task
    if adapter == "connector_write":
        from backend.modules.ontology.operations.connector_write import execute

        return execute
    if adapter == "route_planning":
        from backend.modules.ontology.operations.route_planning import execute_route_planning

        return execute_route_planning
    raise RuntimeError(f"unsupported worker-backed operation adapter {adapter!r}")


__all__ = [
    "claim_operation_execution",
    "execute_claimed_operation",
    "record_execution_failure",
    "record_execution_interruption",
]
