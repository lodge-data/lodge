"""Queued execution for managed-pipeline agent-task nodes.

Agent-task nodes used to run inline inside the pipeline-advance actor: one
advance executed one agent at a time on a single shared session, so a
"parallel" definition ran serially, one killed connection cascaded
``PendingRollbackError`` across every node in the run, and the advance
transaction idled through multi-minute generations under the database's
60-second idle-in-transaction kill. Each node now executes as its own
message with its own session, and the run re-advances when the node reaches
a terminal state.

The queue is dedicated (``agent_tasks``) rather than ``managed_pipelines``:
one agent loop legitimately runs for hours, and on a shared queue a burst of
parallel tasks would occupy every consumer thread, parking short advance
messages — the very messages that finalize runs — behind hours-long
generations. Production consumes it with a worker sized for concurrent
agent loops (the ``agent-worker`` compose service); dev workers with an
empty ``LODGE_WORKER_QUEUES`` consume every queue and need no change. If
you set an explicit ``LODGE_WORKER_QUEUES`` list anywhere, it must name
``agent_tasks`` or these messages are silently orphaned.

This actor deliberately does NOT hold the deploy drain lease the advance
actor holds: a 6-hour lease would block every deploy for hours. A deploy's
``Shutdown`` instead resets the node for a fresh attempt without consuming
retry budget, and the advance loop's staleness arm collects nodes whose
worker died without running any handler at all.
"""

from __future__ import annotations

import logging
import uuid

import dramatiq
from dramatiq.middleware import Interrupt

logger = logging.getLogger(__name__)

# Agent tasks legitimately run for hours (AGENT_TASK_MAX_ITERATIONS-bounded
# loops with per-event inactivity timeouts inside).
_AGENT_TASK_TIME_LIMIT_MS = 6 * 60 * 60 * 1000


@dramatiq.actor(
    queue_name="agent_tasks",
    max_retries=0,
    time_limit=_AGENT_TASK_TIME_LIMIT_MS,
)
def execute_agent_task_node(
    run_node_id: str,
    run_id: str,
    actor_id: str | None = None,
    project_branch_id: str | None = None,
) -> None:
    """Run one dispatched agent-task node and re-advance its pipeline run."""

    from sqlalchemy import text

    from backend.core.middleware.tenant_context import get_tenant_id
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.core.project_branches.runtime import resolve_project_branch_argument
    from backend.modules.managed_pipelines.agent_task_runtime import (
        execute_dispatched_agent_task_node,
        record_agent_node_failure,
        reset_interrupted_agent_node,
    )
    from backend.workers.managed_pipelines import (
        _refresh_settings,
        enqueue_managed_pipeline_advance,
    )
    from backend.workers.runtime import get_session

    try:
        node_id = uuid.UUID(run_node_id)
        parsed_run_id = uuid.UUID(run_id)
        parsed_actor_id = uuid.UUID(actor_id) if actor_id else None
        branch = resolve_project_branch_argument(project_branch_id)
    except (TypeError, ValueError) as exc:
        logger.warning(
            "Dropping agent task message with malformed arguments (%r, %r, %r, %r): %s",
            run_node_id,
            run_id,
            actor_id,
            project_branch_id,
            exc,
        )
        return

    with selected_branch_scope(branch):
        # DB-stored setting overrides carry the operator-selected agent model
        # and its provider keys; without them the loop silently falls back to
        # a different provider (same reason the advance actor refreshes).
        _refresh_settings()
        try:
            with get_session() as session:
                # The database kills backends idle in transaction for 60s
                # (Azure `idle_in_transaction_session_timeout`), and an agent
                # loop legitimately idles mid-transaction through multi-minute
                # LLM generations, so a node could die mid-INSERT this way. Widen the guard for THIS
                # connection only; the finally restores the server default
                # before the connection returns to the pool.
                session.execute(text("SET idle_in_transaction_session_timeout = '7200000'"))
                try:
                    execute_dispatched_agent_task_node(session, run_node_id=node_id)
                finally:
                    try:
                        session.rollback()
                        session.execute(text("SET idle_in_transaction_session_timeout = DEFAULT"))
                    except Exception:  # noqa: BLE001 - a dead connection cannot be reset
                        logger.debug(
                            "could not restore idle_in_transaction_session_timeout",
                            exc_info=True,
                        )
        except Interrupt as exc:
            # ``TimeLimitExceeded`` and ``Shutdown`` subclass ``Interrupt``
            # (a BaseException), so a plain ``except Exception`` never sees
            # a deploy restart or time-limit kill and the node would sit in
            # ``running`` forever. Reset for a fresh attempt, then re-raise
            # so dramatiq's own interrupt handling is unchanged.
            logger.warning(
                "agent task node %s interrupted during execution: %s",
                node_id,
                type(exc).__name__,
            )
            with get_session() as session:
                reset_interrupted_agent_node(session, run_node_id=node_id, exc=exc)
            raise
        except Exception as exc:  # noqa: BLE001 - the node must reach a terminal state
            logger.exception("agent task node %s failed", node_id)
            with get_session() as session:
                record_agent_node_failure(session, run_node_id=node_id, exc=exc)
        finally:
            enqueue_managed_pipeline_advance(
                run_id=parsed_run_id,
                actor_id=parsed_actor_id,
                project_branch_id=branch,
                tenant_id=get_tenant_id(),
            )


__all__ = ["execute_agent_task_node"]
