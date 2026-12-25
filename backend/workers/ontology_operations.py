"""Generic durable worker for ontology operation executions."""

from __future__ import annotations

import logging
import uuid
from contextlib import nullcontext

import dramatiq

import backend.workers.runtime as _runtime

logger = logging.getLogger(__name__)

# The durable execution deadline is four hours. Dramatiq is a final process
# guard with enough unwind room for the fenced failure path to persist.
_TIME_LIMIT_MS = 14_700_000


@dramatiq.actor(queue_name="managed_pipelines", max_retries=0, time_limit=_TIME_LIMIT_MS)
def run_ontology_operation_execution(
    execution_id: str,
    project_branch_id: str | None = None,
) -> None:
    """Claim and execute one adapter selected by its durable execution row."""
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.core.project_branches.runtime import resolve_project_branch_argument

    try:
        parsed_execution_id = uuid.UUID(execution_id)
        parsed_branch_id = resolve_project_branch_argument(project_branch_id)
    except (TypeError, ValueError):
        logger.warning("Ontology operation execution rejected: invalid execution or branch id")
        return

    with selected_branch_scope(parsed_branch_id):
        from backend.core.runtime import FAILURE_ERROR, Refused, run_lease
        from backend.core.runtime.actor import guard_run
        from backend.models.knowledge.ontology_operation_executions import (
            OntologyOperationExecution,
        )
        from backend.modules.ontology.operations.agent_interruption import AGENT_TASK_ADAPTER
        from backend.modules.ontology.operations.execution_run_kind import (
            OPERATION_EXECUTION_RUN_KIND,
        )
        from backend.modules.ontology.operations.execution_worker import (
            claim_operation_execution,
            execute_claimed_operation,
            offer_next_waiting_execution,
            record_execution_failure,
            record_execution_interruption,
        )

        with _runtime.get_session() as session:
            claim = claim_operation_execution(
                session,
                execution_id=parsed_execution_id,
            )
            execution = session.get(OntologyOperationExecution, parsed_execution_id)
            adapter = execution.adapter if execution is not None else None
            session.commit()
        if isinstance(claim, Refused):
            logger.info(
                "Ontology operation execution %s not claimed: %s",
                parsed_execution_id,
                claim.reason,
            )
            return

        token = claim.lease_token

        def work() -> None:
            with (
                run_lease(
                    OPERATION_EXECUTION_RUN_KIND,
                    parsed_execution_id,
                    lease_token=token,
                ) as lease,
                # Agent tasks and rule functions can outlive shutdown grace.
                # Record interruption so safe attempts can be handed back.
                (
                    _runtime.interrupt_on_worker_shutdown()
                    if adapter in {AGENT_TASK_ADAPTER, "rule_function"}
                    else nullcontext()
                ),
            ):
                with _runtime.get_session() as session:
                    execute_claimed_operation(
                        session,
                        execution_id=parsed_execution_id,
                        lease_token=token,
                        lease_check=lease.check,
                        prepare_terminalization=lease.prepare_terminalization,
                    )

        def record_failure(
            *,
            run_id: uuid.UUID,
            lease_token: uuid.UUID,
            message: str,
            failure_kind: str | None = None,
        ) -> None:
            with _runtime.get_session() as session:
                record_execution_failure(
                    session,
                    execution_id=run_id,
                    lease_token=lease_token,
                    message=message,
                    failure_kind=failure_kind or FAILURE_ERROR,
                )

        def record_interruption(
            *,
            run_id: uuid.UUID,
            lease_token: uuid.UUID,
            message: str,
            failure_kind: str | None = None,
        ) -> None:
            del failure_kind
            record_execution_interruption(
                _runtime.get_session,
                execution_id=run_id,
                lease_token=lease_token,
                message=message,
            )

        try:
            guard_run(
                run_id=parsed_execution_id,
                lease_token=token,
                label="ontology operation execution",
                work=work,
                record_failure=record_failure,
                record_interruption=record_interruption,
            )
        finally:
            # Finished or failed, the slot is free: offer it to the next of
            # this project's executions that was refused for want of one.
            try:
                with _runtime.get_session() as session:
                    offer_next_waiting_execution(session, execution_id=parsed_execution_id)
            except Exception:
                logger.exception("could not offer the freed slot after %s", parsed_execution_id)


__all__ = ["run_ontology_operation_execution"]
