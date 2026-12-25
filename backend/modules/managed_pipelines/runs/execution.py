"""Execution helpers for governed managed-pipeline runs.

* ``connector_sync`` dispatches the current connector sync job and
  reconciles its terminal ``IngestionJob`` status on later advances.
* ``transform_run`` executes the existing SQL/Python transform
  executors once all required upstream dependencies have succeeded.
Ontology projection and entity resolution are enforced at the pipeline
asset-materialization border after terminal assets are produced.

The executor is deliberately state-machine shaped: a run may remain
``running`` between advances while an async step (a connector sync) runs.
A worker advance commits after every step (``runs/handoff.py``).
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Any, Optional, cast

from sqlmodel import Session

import backend.modules.managed_pipelines.apply_mapping_runtime as _apply_mapping_runtime
import backend.modules.managed_pipelines.definitions.snapshots as _definition_snapshots
import backend.modules.managed_pipelines.dispatch.contracts as _dispatch_contracts
import backend.modules.managed_pipelines.events.service as _events
import backend.modules.managed_pipelines.graph.execution as _execution_graph
import backend.modules.managed_pipelines.model_runtime as _model_runtime
import backend.modules.managed_pipelines.model_training_runtime as _model_training_runtime
import backend.modules.managed_pipelines.runs.access_wait as _access_wait
import backend.modules.managed_pipelines.runs.handoff as _handoff
import backend.modules.managed_pipelines.runs.node_dispatch as _node_dispatch
import backend.modules.managed_pipelines.runs.state as _run_state
import backend.modules.managed_pipelines.runs.stream_idle as _stream_idle
import backend.modules.managed_pipelines.runs.streaming as _streaming
import backend.modules.managed_pipelines.runtime.connector as _connector_runtime
import backend.modules.managed_pipelines.runtime.transform as _transform_runtime
from backend.core.connectors.security.requirements import ConnectionRequired
from backend.core.db.lock_contention import is_lock_contention, is_transaction_abort
from backend.core.jobs.cancel_flag import is_run_cancel_requested
from backend.core.transforms.errors import TransformExecutionError, TransformResult
from backend.core.transforms.incremental import IncrementalInputs
from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.models.pipelines.enums import (
    ManagedPipelineNodeType,
    ManagedPipelineRunStatus,
)
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.models.transforms.storage import Transform
from backend.modules.managed_pipelines.errors import ManagedPipelineAccessRefreshing
from backend.modules.managed_pipelines.runs.execution_entrypoints import (
    advance_active_pipeline_runs,
    advance_pipeline_run,
    dispatch_due_pipeline_triggers,
    dispatch_pipeline_triggers_for_connector_completion,
    run_managed_pipeline_scheduler_tick,
    start_or_reuse_stream_run,
    start_pipeline_run,
)
from backend.modules.managed_pipelines.runs.execution_helpers import (
    _agent_node_stale_kind,
    _blocked_status_for_validation_error,
    _coalesce_connector_sync_conflict,
    _definition_scope,
    _finalize_run,
    _max_attempts,
    _operation_node_stale,
    _run_nodes_by_key,
    _try_lock_pipeline_run,
    _utcnow,
    try_lock_pipeline_definition_for_run_writes,
)
from backend.modules.managed_pipelines.runs.node_transaction import _dispatch_isolated
from backend.modules.managed_pipelines.service import (
    ManagedPipelineConflictError,
    ManagedPipelineNotFoundError,
    ManagedPipelineValidationError,
    get_pipeline_run,
)

logger = logging.getLogger(__name__)
ManagedPipelineDispatchSummary = _dispatch_contracts.ManagedPipelineDispatchSummary
FINGERPRINT_KEY_COMPLETED_CONNECTOR_ID = _dispatch_contracts.FINGERPRINT_KEY_COMPLETED_CONNECTOR_ID
FINGERPRINT_KEY_COMPLETED_INGESTION_JOB_ID = (
    _dispatch_contracts.FINGERPRINT_KEY_COMPLETED_INGESTION_JOB_ID
)


def _execute_transform(
    session: Session,
    transform: Transform,
    *,
    downstream_policy: str | None = None,
    materialization_context: dict[str, Any] | None = None,
    incremental: IncrementalInputs | None = None,
) -> TransformResult:
    return _transform_runtime.execute_transform(
        session,
        transform,
        downstream_policy=downstream_policy,
        materialization_context=materialization_context,
        incremental=incremental,
    )


def _dispatch_transform_node(
    session: Session,
    *,
    project: Project,
    definition_node: _execution_graph.ExecutionNode,
    run_node: ManagedPipelineRunNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
    actor_id: Optional[uuid.UUID],
    now: datetime,
) -> None:
    _transform_runtime.dispatch_transform_node(
        session,
        project=project,
        definition_node=definition_node,
        run_node=run_node,
        run_nodes=run_nodes,
        actor_id=actor_id,
        now=now,
        execute_transform_fn=_execute_transform,
    )


def _cancel_run(
    session: Session,
    run: ManagedPipelineRun,
    run_nodes: dict[str, ManagedPipelineRunNode],
    status_snapshot: dict[str, str],
    *,
    now: datetime,
) -> ManagedPipelineRun:
    """Honour an operator's cancel: stop open nodes and finalize the run."""
    _access_wait.release_held_for_cancel(run_nodes)
    _connector_runtime.cancel_pending_and_running(session, run, run_nodes, now)
    _events.emit_node_diff_events(session, run, status_snapshot, run_nodes, now=_utcnow())
    _finalize_run(session, run, now=_utcnow())
    session.flush()
    return run


def _advance_pipeline_run(
    session: Session,
    *,
    project: Project,
    run_id: uuid.UUID,
    actor_id: Optional[uuid.UUID] = None,
    now: Optional[datetime] = None,
) -> ManagedPipelineRun:
    now = now or _utcnow()
    # Ordered before the run lock: the contended rows are the definition's
    # nodes, shared by every run of the workflow, so serializing per run is
    # not enough to stop cross-run deadlocks.
    _run_lookup = session.get(ManagedPipelineRun, run_id)
    if _run_lookup is not None and not try_lock_pipeline_definition_for_run_writes(
        session, definition_id=_run_lookup.definition_id
    ):
        logger.debug("another advance holds pipeline run %s's workflow; retrying", run_id)
        _streaming.enqueue_next_advance(
            _run_lookup, actor_id, delay_seconds=_streaming.CONTENDED_RETRY_SECONDS
        )
        return get_pipeline_run(session, project=project, run_id=run_id)
    run = _try_lock_pipeline_run(session, project=project, run_id=run_id)
    if run is None:
        logger.debug("pipeline run %s is already being advanced; skipping duplicate nudge", run_id)
        return get_pipeline_run(session, project=project, run_id=run_id)
    if run.status in _run_state.TERMINAL_RUN_STATUSES:
        return run
    definition = session.get(ManagedPipelineDefinition, run.definition_id)
    if definition is None:
        raise ManagedPipelineNotFoundError("pipeline definition not found")
    _definition_scope(definition, project)
    from backend.modules.managed_pipelines.actor_access import resolve_run_actor

    actor_id = resolve_run_actor(session, project, run, now)
    if actor_id is None:
        return run
    run.actor_id = actor_id
    definition_nodes = _definition_snapshots.definition_nodes_by_key(
        session,
        definition,
        run.definition_version,
    )
    ordered_nodes = _execution_graph.topological_nodes(definition_nodes)
    run_nodes = _run_nodes_by_key(session, run)
    ignore_outside_scope_dependencies = (run.input_fingerprints or {}).get(
        "run_scope"
    ) == "start_from_node"
    max_attempts = _max_attempts(
        _definition_snapshots.retry_policy_for_version(session, definition, run.definition_version)
    )

    if run.started_at is None:
        run.started_at = now
    run.status = ManagedPipelineRunStatus.RUNNING.value
    session.add(run)

    # Snapshot every run-node's status BEFORE any reconciliation / dispatch in
    # this advance; the end of the function diffs against it for the per-node
    # activity-log events, so a repeat advance with no work emits none.
    status_snapshot = _run_state.status_snapshot(run_nodes)

    # Honour operator-requested cancellation. The Redis flag is the
    # cheap "operator wants out" signal set by ``POST /runs/{id}/cancel``.
    # Doing the check here (before reconciliation and dispatch, and before a
    # live run's wait for its next window) makes cancel responsive between
    # windows; the dispatcher loop checks it again before each node so a
    # cancel mid-run takes effect at the next node boundary.
    if is_run_cancel_requested(run.id):
        return _cancel_run(session, run, run_nodes, status_snapshot, now=now)

    from backend.modules.managed_pipelines.runs.execution_fence import (
        recover_interrupted_transform_nodes,
    )

    recover_interrupted_transform_nodes(session, run, run_nodes, max_attempts=max_attempts, now=now)
    held = _stream_idle.hold_window(session, run, run_nodes, now=now)
    if held == "end":
        _finalize_run(session, run, now=now)
    if held is not None:
        session.flush()
        return run

    # A step held only for access to catch up has finished its work; put it
    # back to succeeded so the seal below retries it, not its own reconcile.
    _access_wait.resume_access_waits(session, run_nodes)
    for run_node in list(run_nodes.values()):
        if run_node.status == "running" and run_node.node_type == "datatable_materialization":
            if _apply_mapping_runtime.is_waiting_for_materialization(run_node):
                _apply_mapping_runtime.resume_when_materialization_done(session, run_node, now)
                continue
            from backend.modules.managed_pipelines.ontology.readiness_nodes import (
                reconcile_node_readiness,
            )

            reconcile_node_readiness(session, run, run_node, now)
        elif (
            run_node.status == ManagedPipelineRunStatus.RUNNING.value
            and run_node.node_type == ManagedPipelineNodeType.CONNECTOR_SYNC.value
        ):
            if _connector_runtime.reconcile_connector_node(
                session,
                run_node,
                now,
                max_attempts=max_attempts,
            ):
                run_nodes[run_node.node_key] = run_node
        elif (
            run_node.status == ManagedPipelineRunStatus.RUNNING.value
            and run_node.node_type == ManagedPipelineNodeType.MODEL_PREDICT.value
        ):
            if _model_runtime.reconcile_model_predict_node(session, run_node, now):
                run_nodes[run_node.node_key] = run_node
        elif (
            run_node.status == ManagedPipelineRunStatus.RUNNING.value
            and run_node.node_type == ManagedPipelineNodeType.MODEL_TRAIN.value
        ):
            if _model_training_runtime.reconcile_model_train_node(session, run_node, now):
                run_nodes[run_node.node_key] = run_node
        elif (
            run_node.status == ManagedPipelineRunStatus.RUNNING.value
            and run_node.node_type == ManagedPipelineNodeType.AGENT_RUN.value
        ):
            # Queued agent executions normally reach a terminal state via
            # their worker actor; this arm collects the two silent-death
            # shapes the actor cannot handle (SIGKILLed worker holding the
            # claim; lost queue message that never claimed).
            agent_stale_kind = _agent_node_stale_kind(run_node, now)
            if agent_stale_kind == "claimed":
                if run_node.attempt_count < max_attempts:
                    _run_state.reset_node_for_retry(
                        run_node,
                        message=(
                            "agent execution never reported completion "
                            "(worker died mid-run); re-queuing a fresh attempt"
                        ),
                    )
                else:
                    _run_state.mark_node_failed(
                        run_node,
                        now=_utcnow(),
                        message=(
                            "agent execution did not report completion before "
                            "the execution timeout; start a fresh run"
                        ),
                        kind="ManagedPipelineOperationTimeout",
                        where=f"node_key={run_node.node_key}",
                    )
                session.add(run_node)
                run_nodes[run_node.node_key] = run_node
            elif agent_stale_kind == "unclaimed":
                _run_state.reset_node_for_retry(
                    run_node,
                    message="queued agent execution message was lost; re-dispatching",
                )
                # A lost message never ran anything; hand the attempt back so
                # broker loss does not consume the node's retry budget.
                _run_state.refund_attempt(run_node)
                session.add(run_node)
                run_nodes[run_node.node_key] = run_node
        elif (
            run_node.status == ManagedPipelineRunStatus.RUNNING.value
            and run_node.node_type == ManagedPipelineNodeType.FUNCTION_RUN.value
            and _operation_node_stale(run_node, now)
        ):
            _run_state.mark_node_failed(
                run_node,
                now=_utcnow(),
                message=(
                    "function did not report completion before the "
                    "execution timeout; start a fresh run"
                ),
                kind="ManagedPipelineOperationTimeout",
                where=f"node_key={run_node.node_key}",
            )
            session.add(run_node)
            run_nodes[run_node.node_key] = run_node

    # Self-heal a run parked by the old approval gate. Nothing parks any more,
    # but runs that were already waiting when this shipped must not be stuck
    # forever -- resetting the node to pending lets the dispatcher re-run it,
    # execute whatever is approved, and finalize. No migration is needed
    # because the next advance does it, and the reset is idempotent.
    #
    # The AWAITING_APPROVAL value itself stays in the enum so those persisted
    # rows still parse on the way through.
    for run_node in list(run_nodes.values()):
        if run_node.status == ManagedPipelineRunStatus.AWAITING_APPROVAL.value:
            run_node.status = ManagedPipelineRunStatus.PENDING.value
            run_node.completed_at = None
            session.add(run_node)
            run_nodes[run_node.node_key] = run_node

    _node_dispatch.seal_reconciled_outputs(
        session,
        project=project,
        run=run,
        definition_nodes=definition_nodes,
        run_nodes=run_nodes,
        now=now,
    )

    deferred: set[str] = set()
    progressed = True
    while progressed:
        progressed = False
        for definition_node in ordered_nodes:
            if is_run_cancel_requested(run.id):
                return _cancel_run(session, run, run_nodes, status_snapshot, now=_utcnow())
            candidate = run_nodes.get(definition_node.node_key)
            if (
                candidate is None
                or candidate.status != ManagedPipelineRunStatus.PENDING.value
                or definition_node.node_key in deferred
            ):
                continue
            run_node = candidate
            blocked = _execution_graph.dependency_blocked_reason(
                definition_node,
                run_nodes,
                ignore_outside_partial_scope=ignore_outside_scope_dependencies,
            )
            if blocked:
                if all(
                    run_nodes[str(dep.get("node_key"))].status
                    not in _run_state.OPEN_RUN_NODE_STATUSES
                    for dep in definition_node.dependencies or []
                    if str(dep.get("node_key")) in run_nodes
                ):
                    _run_state.mark_node_skipped(run_node, now=now, reason=blocked)
                    session.add(run_node)
                    progressed = True
                continue
            if not _execution_graph.dependencies_ready(
                definition_node,
                run_nodes,
                ignore_outside_partial_scope=ignore_outside_scope_dependencies,
            ):
                continue
            run_node.attempt_count += 1
            try:
                _dispatch_isolated(
                    session,
                    project=project,
                    definition_node=definition_node,
                    run_node=run_node,
                    run_nodes=run_nodes,
                    ordered_nodes=ordered_nodes,
                    actor_id=actor_id,
                    now=now,
                )
            except ConnectionRequired as exc:
                detail = cast(dict[str, Any], exc.detail)
                _run_state.mark_node_failed(
                    run_node,
                    now=_utcnow(),
                    message=detail["message"],
                    status=ManagedPipelineRunStatus.BLOCKED.value,
                    kind="connection_required",
                    where=f"node_key={definition_node.node_key}",
                )
                run_node.error_samples = [
                    {**run_node.error_samples[0], "connection": detail["connection"]}
                ]
                session.add(run_node)
            except TransformExecutionError as exc:
                if is_lock_contention(exc) or is_transaction_abort(exc):
                    raise
                if is_run_cancel_requested(run.id):
                    return _cancel_run(session, run, run_nodes, status_snapshot, now=_utcnow())
                if run_node.attempt_count < max_attempts:
                    _run_state.reset_node_for_retry(run_node, message=str(exc), exc=exc)
                else:
                    _run_state.mark_node_failed(
                        run_node,
                        now=_utcnow(),
                        message=str(exc),
                        exc=exc,
                        kind=type(exc).__name__,
                        where=f"node_key={definition_node.node_key}",
                    )
                session.add(run_node)
            except ManagedPipelineAccessRefreshing:
                # Its inputs are hidden while project access updates; nothing
                # ran, so it runs again once they are readable.
                _access_wait.defer_for_access(run_node)
                session.add(run_node)
                deferred.add(definition_node.node_key)
                continue
            except (ManagedPipelineConflictError, ManagedPipelineValidationError) as exc:
                if is_run_cancel_requested(run.id):
                    return _cancel_run(session, run, run_nodes, status_snapshot, now=_utcnow())
                if _coalesce_connector_sync_conflict(run_node, definition_node, exc):
                    session.add(run_node)
                    run_nodes[run_node.node_key] = run_node
                    progressed = True
                    continue
                blocked_status = _blocked_status_for_validation_error(
                    definition_node,
                    exc,
                )
                _run_state.mark_node_failed(
                    run_node,
                    now=_utcnow(),
                    message=str(exc),
                    status=blocked_status or ManagedPipelineRunStatus.FAILED.value,
                    exc=exc,
                    kind=type(exc).__name__,
                    where=f"node_key={definition_node.node_key}",
                    include_traceback=False,
                )
                session.add(run_node)
            except Exception as exc:
                if not session.is_active or is_transaction_abort(exc):
                    # Session.is_active does not expose PostgreSQL's aborted
                    # transaction state. Roll back before any failure writes.
                    raise
                if _streaming.defer_contended_node(run_node, exc):
                    session.add(run_node)
                    deferred.add(definition_node.node_key)
                    continue
                logger.exception(
                    "managed pipeline node %s failed unexpectedly",
                    definition_node.node_key,
                )
                message = _run_state.unexpected_failure_message(exc)
                if run_node.attempt_count < max_attempts:
                    _run_state.reset_node_for_retry(run_node, message=message, exc=exc)
                elif is_lock_contention(exc):
                    # Out of attempts, but the step did not fail: another
                    # writer held a lock it needed (a lock timeout or NOWAIT
                    # refusal from a raw query, such as the project access
                    # lock a sibling step's write holds until it commits).
                    # Hand the advance to the worker's contention retry, which
                    # runs it again once that writer commits, as it does for a
                    # wrapped transform error.
                    raise
                else:
                    _run_state.mark_node_failed(
                        run_node,
                        now=_utcnow(),
                        message=message,
                        exc=exc,
                        kind=type(exc).__name__,
                        where=f"node_key={definition_node.node_key}",
                    )
                session.add(run_node)
            run_nodes[run_node.node_key] = run_node
            progressed = True
            status_snapshot = _handoff.checkpoint_advance(
                session, project=project, run=run, run_nodes=run_nodes, before=status_snapshot
            )

    _node_dispatch.seal_engine_skips(
        session, project=project, run_nodes=run_nodes, previous_statuses=status_snapshot
    )
    event_now = _utcnow()
    _events.emit_node_diff_events(session, run, status_snapshot, run_nodes, now=event_now)
    if _streaming.is_stream_run(run):
        if _streaming.finish_advance(session, run, run_nodes, actor_id=actor_id, now=event_now):
            return run
    elif deferred or _access_wait.has_access_wait(run_nodes):
        # A step that lost a lock race, or waits for access to catch up, runs
        # again shortly, not on the scheduler's tick.
        _streaming.enqueue_next_advance(
            run, actor_id, delay_seconds=_streaming.WAITING_RECHECK_SECONDS
        )
    _finalize_run(session, run, now=_utcnow())
    session.flush()
    return run


__all__ = [
    "ManagedPipelineDispatchSummary",
    "advance_active_pipeline_runs",
    "advance_pipeline_run",
    "dispatch_due_pipeline_triggers",
    "dispatch_pipeline_triggers_for_connector_completion",
    "run_managed_pipeline_scheduler_tick",
    "start_or_reuse_stream_run",
    "start_pipeline_run",
]
