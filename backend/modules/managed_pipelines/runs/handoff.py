"""Make a worker advance of a pipeline run resumable across a deploy.

The deployer holds a worker while any drain lease is live, and past the
resumable ceiling restarts it only through leases marked ``resume=handoff``
(``scripts/lib/deploy-drain.sh``). Pipeline advances took leases without that
mark, so on Oct 29 2026 a stream of timer-started runs kept the worker on the
old release for over an hour. They now carry it, which is honest only because
an interrupted advance loses nothing it finished:

- **Checkpoints.** The worker's advance commits after every node it
  dispatches. A node that finished is durable before the next one starts, so
  an interruption can only lose the node in flight.
- **Handoff.** On SIGTERM dramatiq raises ``Shutdown`` in the advance
  (``notify_shutdown``). The worker returns the inline node it interrupted to
  ``pending`` with its attempt refunded, offers a fresh advance, and exits.
  The next worker, on the new release, dispatches only what is not done.
- **Marker.** A statement that outlasts the shutdown grace is SIGKILLed with
  the process, and no handoff runs. The shutdown hook records which runs
  were in flight first, so the next advance's recovery refunds that attempt
  instead of charging the run's retry budget for a deploy. A worker that dies
  on its own (an OOM, a crash loop) leaves no marker and is charged as before.
- **Access refresh.** While the run's workflow is held for classification,
  the hold hides the run's own steps (they are read through its workflow). An advance
  that loses sight of them mid-step cannot record anything, so the worker
  leaves the same marker with the reason ``access_refresh`` and advances again
  later; the recovery then requeues the step without charging it.
"""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone

from sqlalchemy import event, text
from sqlmodel import Session, select

import backend.modules.managed_pipelines.events.service as _events
import backend.modules.managed_pipelines.runs.node_dispatch as _node_dispatch
import backend.modules.managed_pipelines.runs.state as _run_state
from backend.core.clients.redis import get_redis
from backend.models.pipelines.enums import ManagedPipelineNodeType
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.runs.execution_fence import holds_execution_lock

logger = logging.getLogger(__name__)

HANDOFF_MESSAGE = "worker restarted for a deploy; this step resumes on the next worker"
ACCESS_REFRESH_MESSAGE = "project access was updating; this step runs again once it finishes"
MARKER_TTL_SECONDS = 86_400

#: Why a run's last executor stopped without the step being at fault.
HANDOFF_SHUTDOWN = "shutdown"
HANDOFF_ACCESS_REFRESH = "access_refresh"
_HANDOFF_KINDS = {
    HANDOFF_SHUTDOWN: ("WorkerShutdownHandoff", HANDOFF_MESSAGE),
    HANDOFF_ACCESS_REFRESH: ("AccessRefreshHandoff", ACCESS_REFRESH_MESSAGE),
}

_inflight: set[uuid.UUID] = set()
_inflight_lock = threading.Lock()


class AdvanceYielded(Exception):
    """Another advance of the workflow took its write lock at a checkpoint.

    Everything before the checkpoint is committed; the caller offers a later
    advance, exactly as for an advance that found the workflow busy up front.
    """


def _marker_key(run_id: uuid.UUID) -> str:
    return f"lodge:pipeline_run_handoff:{run_id}"


@contextmanager
def advancing(run_id: uuid.UUID) -> Iterator[None]:
    """Record that this process is advancing ``run_id`` until the block ends."""

    with _inflight_lock:
        _inflight.add(run_id)
    try:
        yield
    finally:
        with _inflight_lock:
            _inflight.discard(run_id)


def mark_inflight_for_shutdown() -> None:
    """Worker-shutdown hook: mark every run this process is advancing."""

    with _inflight_lock:
        run_ids = list(_inflight)
    if not run_ids:
        return
    try:
        pipe = get_redis().pipeline(transaction=False)
        for run_id in run_ids:
            pipe.setex(_marker_key(run_id), MARKER_TTL_SECONDS, HANDOFF_SHUTDOWN)
        pipe.execute()
    except Exception:  # noqa: BLE001 - without it a killed step is charged an attempt
        logger.exception("Could not record pipeline shutdown handoff markers")


def mark_access_refresh_handoff(run_id: uuid.UUID) -> None:
    """Record that ``run_id``'s advance stopped because project access was updating."""

    try:
        get_redis().setex(_marker_key(run_id), MARKER_TTL_SECONDS, HANDOFF_ACCESS_REFRESH)
    except Exception:  # noqa: BLE001 - without it the requeued step is charged an attempt
        logger.exception("Could not record pipeline access-refresh handoff marker for %s", run_id)


def consume_handoff_marker(session: Session, run_id: uuid.UUID) -> str | None:
    """Why the run's last executor stopped without the step at fault, or None.

    The marker is cleared once ``session`` commits the recovery it justified;
    a recovery that rolls back leaves it for the next attempt.
    """

    try:
        raw = get_redis().get(_marker_key(run_id))
    except Exception:  # noqa: BLE001 - fail closed: charge the attempt as before
        logger.exception("Could not read pipeline handoff marker for %s", run_id)
        return None
    if raw is None:
        return None
    reason = raw.decode() if isinstance(raw, bytes) else str(raw)
    # Markers written before reasons existed hold "1"; only a shutdown wrote them.
    if reason not in _HANDOFF_KINDS:
        reason = HANDOFF_SHUTDOWN
    event.listen(session, "after_commit", lambda _session: clear_handoff_marker(run_id), once=True)
    return reason


def clear_handoff_marker(run_id: uuid.UUID) -> None:
    try:
        get_redis().delete(_marker_key(run_id))
    except Exception:  # noqa: BLE001 - the marker expires on its own
        logger.exception("Could not clear pipeline shutdown handoff marker for %s", run_id)


def is_inline_in_flight(node: ManagedPipelineRunNode) -> bool:
    """A step this executor runs itself, interrupted mid-run.

    Other running steps wait on work elsewhere (a connector sync, a table
    build, an agent run) that continues without this executor and is
    reconciled by the next advance.
    """

    return (
        node.status == "running"
        and node.node_type == ManagedPipelineNodeType.TRANSFORM_RUN.value
        and (node.counts or {}).get("phase") == "executing"
    )


def requeue_interrupted_node(node: ManagedPipelineRunNode, reason: str = HANDOFF_SHUTDOWN) -> None:
    """Return a step stopped through no fault of its own to ``pending`` without charging it."""

    kind, message = _HANDOFF_KINDS[reason]
    previous_counts = dict(node.counts or {})
    _run_state.reset_node_for_retry(node, message=message)
    _run_state.refund_attempt(node)
    node.error_samples[-1] = {
        **node.error_samples[-1],
        "kind": kind,
        "previous_counts": previous_counts,
    }


def hand_back_after_shutdown(session: Session, run_id: uuid.UUID) -> ManagedPipelineRun | None:
    """Requeue the inline steps a shutdown interrupted; the run if it continues.

    Runs in a fresh transaction after the interrupted one rolled back, under
    the run's own tenant and principal scope. Returns None for a run that no
    longer exists or already ended, which needs no further advance.
    """

    run = session.get(ManagedPipelineRun, run_id)
    if run is None or run.status in _run_state.TERMINAL_RUN_STATUSES:
        return None
    nodes = session.exec(
        select(ManagedPipelineRunNode).where(ManagedPipelineRunNode.run_id == run_id)
    ).all()
    for node in nodes:
        if is_inline_in_flight(node):
            requeue_interrupted_node(node)
            session.add(node)
    return run


def checkpoint_advance(
    session: Session,
    *,
    project: Project,
    run: ManagedPipelineRun,
    run_nodes: dict[str, ManagedPipelineRunNode],
    before: dict[str, str],
) -> dict[str, str]:
    """Commit the steps finished since ``before``; return the new baseline.

    Only an exclusive worker executor checkpoints. A start that advances
    inside an API request, or a scheduler tick, keeps its single transaction.
    The step events and skip receipts the end of the advance would write for
    these steps are written now, so nothing is emitted twice or lost.
    """

    if not holds_execution_lock(session, run.id):
        return before
    _node_dispatch.seal_engine_skips(
        session, project=project, run_nodes=run_nodes, previous_statuses=before
    )
    _events.emit_node_diff_events(session, run, before, run_nodes, now=datetime.now(timezone.utc))
    definition_id = run.definition_id
    session.commit()
    bound_advance_statements(session)
    from backend.modules.asset_graph.dispatch.retry import (
        dispatch_post_commit_materializations,
    )

    dispatch_post_commit_materializations(session)
    # COMMIT released the workflow's write lock; take it again or yield.
    from backend.modules.managed_pipelines.runs.execution_helpers import (
        try_lock_pipeline_definition_for_run_writes,
    )

    if not try_lock_pipeline_definition_for_run_writes(session, definition_id=definition_id):
        raise AdvanceYielded(f"pipeline run {run.id} yielded its workflow lock")
    return _run_state.status_snapshot(run_nodes)


#: Bounds for an advance transaction. Generous against the actor's one-hour
#: time limit, because a pipeline node legitimately runs long queries; the
#: point is that neither is *unbounded*. A writer that waits forever on a lock
#: while holding every lock it already took is what freezes every other
#: writer, and one runaway statement is what turns a slow pipeline into a
#: frozen app.
ADVANCE_STATEMENT_TIMEOUT_MS = 30 * 60 * 1000
ADVANCE_LOCK_TIMEOUT_MS = 15 * 1000


def bound_advance_statements(session: Session) -> None:
    """Bound this transaction's statements and lock waits.

    ``SET LOCAL`` rather than ``SET``: a session-level setting outlives the
    transaction and rides the pooled connection into unrelated work. Because
    the bounds end at COMMIT, every checkpoint sets them again.
    """

    session.execute(text(f"SET LOCAL statement_timeout = '{ADVANCE_STATEMENT_TIMEOUT_MS}ms'"))
    session.execute(text(f"SET LOCAL lock_timeout = '{ADVANCE_LOCK_TIMEOUT_MS}ms'"))


__all__ = [
    "ACCESS_REFRESH_MESSAGE",
    "ADVANCE_LOCK_TIMEOUT_MS",
    "ADVANCE_STATEMENT_TIMEOUT_MS",
    "HANDOFF_MESSAGE",
    "AdvanceYielded",
    "advancing",
    "bound_advance_statements",
    "checkpoint_advance",
    "HANDOFF_ACCESS_REFRESH",
    "HANDOFF_SHUTDOWN",
    "clear_handoff_marker",
    "consume_handoff_marker",
    "hand_back_after_shutdown",
    "is_inline_in_flight",
    "mark_access_refresh_handoff",
    "mark_inflight_for_shutdown",
    "requeue_interrupted_node",
]
