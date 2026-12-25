"""Locking, scoping, retry, and finalization helpers for run advancement."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import text
from sqlmodel import Session, select

import backend.modules.managed_pipelines.definitions.snapshots as _definition_snapshots
import backend.modules.managed_pipelines.graph.execution as _execution_graph
import backend.modules.managed_pipelines.runs.finalization as _run_finalization
import backend.modules.managed_pipelines.runs.state as _run_state
from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.models.pipelines.enums import (
    ManagedPipelineNodeType,
    ManagedPipelineRunStatus,
)
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.service import (
    ManagedPipelineNotFoundError,
    run_nodes_for_run,
)

_INLINE_OPERATION_STALE_AFTER = timedelta(seconds=90)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _definition_scope(definition: ManagedPipelineDefinition, project: Project) -> None:
    if definition.project_id != project.id or definition.tenant_id != project.tenant_id:
        raise ManagedPipelineNotFoundError("pipeline definition not found")


def _run_nodes_by_key(
    session: Session,
    run: ManagedPipelineRun,
) -> dict[str, ManagedPipelineRunNode]:
    return {node.node_key: node for node in run_nodes_for_run(session, run.id)}


def lock_pipeline_definition_for_run_writes(
    session: Session,
    *,
    definition_id: uuid.UUID,
) -> None:
    """Serialize run-node writes across every run of one definition.

    Writing ``managed_pipeline_run_nodes`` takes an implicit ``FOR KEY SHARE``
    lock on the parent ``managed_pipeline_nodes`` row (the FK target). Those
    parent rows belong to the DEFINITION and are shared by every run of it, so
    two different runs of the same workflow deadlock each other when they
    touch the same node set in different orders -- even though each already
    holds its own run-level lock:

        Process A waits for ShareLock on transaction T2; blocked by B.
        Process B waits for ShareLock on transaction T1; blocked by A.
        while locking tuple in relation "managed_pipeline_nodes"

    This happens when a scheduler-driven advance overlaps an
    agent-started run of the same workflow. ``_try_lock_pipeline_run``
    cannot prevent it: it locks the run row, and the contended rows are the
    definition's.

    Transaction-scoped, released on commit or rollback. This blocks (no
    ``skip_locked``) because both callers must eventually do their work --
    the goal is ordering, not skipping.
    """
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": _definition_run_writes_key(definition_id)},
    )


def try_lock_pipeline_definition_for_run_writes(
    session: Session,
    *,
    definition_id: uuid.UUID,
) -> bool:
    """Take the definition's run-write lock if it is free; never wait for it.

    An advance is a nudge: when another advance of the same workflow holds the
    lock, it is doing that work right now. Waiting for it under the worker's
    lock timeout turned a duplicate nudge of a live run into a failed run, so
    the caller skips and asks for a later advance instead. Re-entrant: a
    transaction that already holds the lock (a start that advances
    immediately) takes it again.
    """
    return bool(
        session.execute(
            text("SELECT pg_try_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": _definition_run_writes_key(definition_id)},
        ).scalar()
    )


def _definition_run_writes_key(definition_id: uuid.UUID) -> str:
    return f"managed_pipeline_definition_run_writes:{definition_id}"


def _try_lock_pipeline_run(
    session: Session,
    *,
    project: Project,
    run_id: uuid.UUID,
) -> ManagedPipelineRun | None:
    """Lock a pipeline run for this advance, or return None if another worker owns it.

    Stream runs can be nudged by scheduler ticks, connector completions, and
    immediate next-window enqueueing. Only one worker may reconcile/reset nodes
    for a run at a time; otherwise Postgres can deadlock while two transactions
    mutate the same run-node set in different orders.
    """
    stmt = (
        select(ManagedPipelineRun)
        .where(ManagedPipelineRun.id == run_id)
        .where(ManagedPipelineRun.project_id == project.id)
        .with_for_update(skip_locked=True)
    )
    run = session.exec(stmt).first()
    if run is None:
        return None
    if run.tenant_id != project.tenant_id:
        raise ManagedPipelineNotFoundError("pipeline run not found")
    return run


def _max_attempts(retry_policy: dict) -> int:
    policy = retry_policy or {}
    raw = policy.get("max_attempts", 1)
    if isinstance(raw, bool) or not isinstance(raw, int):
        return 1
    return max(1, min(raw, 10))


def _finalize_run(
    session: Session,
    run: ManagedPipelineRun,
    *,
    now: datetime,
) -> None:
    _run_finalization.finalize_run(
        session,
        run,
        _definition_snapshots.definition_nodes_for_run(session, run),
        now=now,
    )


def _coalesce_connector_sync_conflict(
    run_node: ManagedPipelineRunNode,
    definition_node: _execution_graph.ExecutionNode,
    exc: BaseException,
) -> bool:
    if definition_node.node_type != ManagedPipelineNodeType.CONNECTOR_SYNC.value:
        return False
    if "sync already in progress for this connector" not in str(exc):
        return False
    _run_state.mark_node_skipped(
        run_node,
        now=_utcnow(),
        reason="connector sync already in progress; coalesced with active sync",
    )
    run_node.counts = {"connector_sync_coalesced": 1}
    run_node.error_samples = []
    return True


def _blocked_status_for_validation_error(
    definition_node: _execution_graph.ExecutionNode,
    exc: BaseException,
) -> str | None:
    if definition_node.node_type != ManagedPipelineNodeType.AGENT_RUN.value:
        return None
    message = str(exc)
    blocked_markers = (
        "agent goal is not complete (status: blocked)",
        "required document renderer is unavailable",
    )
    if any(marker in message for marker in blocked_markers):
        return ManagedPipelineRunStatus.BLOCKED.value
    return None


def _operation_node_stale(run_node: ManagedPipelineRunNode, now: datetime) -> bool:
    if run_node.started_at is None:
        return False
    return now - run_node.started_at > _INLINE_OPERATION_STALE_AFTER


def _agent_execution_stale_after() -> timedelta:
    """The worker actor's time limit plus slack: past this a claimed
    execution's worker died without running any handler (SIGKILL, OOM) and
    the claim will never be released by the actor itself. Derived from the
    actor's declared limit so raising one moves the other."""

    from backend.workers.agent_tasks import _AGENT_TASK_TIME_LIMIT_MS

    return timedelta(milliseconds=_AGENT_TASK_TIME_LIMIT_MS) + timedelta(hours=1)


#: An unclaimed dispatch this old means the queued message itself was lost
#: (broker flush, dropped delivery); a healthy queue claims within minutes,
#: and a saturated one within the backlog, not a day.
_AGENT_DISPATCH_STALE_AFTER = timedelta(hours=24)


def _agent_node_stale_kind(run_node: ManagedPipelineRunNode, now: datetime) -> str | None:
    """Classify a running agent node's staleness.

    ``"claimed"``: a worker claimed the execution and died without running
    any failure handler. ``"unclaimed"``: the queued execution message was
    lost before any worker picked it up. ``None``: not stale.
    """

    counts = run_node.counts or {}
    claimed_raw = counts.get("execution_claimed_at")
    if claimed_raw:
        try:
            claimed_at: datetime | None = datetime.fromisoformat(str(claimed_raw))
        except ValueError:
            claimed_at = run_node.started_at
        if claimed_at is not None and now - claimed_at > _agent_execution_stale_after():
            return "claimed"
        return None
    if run_node.started_at is not None and now - run_node.started_at > _AGENT_DISPATCH_STALE_AFTER:
        return "unclaimed"
    return None
