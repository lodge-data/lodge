"""``network_graph_projection`` — GPU-ready ontology graph read model."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from math import ceil
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.network.projections import (
    NETWORK_GRAPH_PROJECTION_ASSET_KEY,
    NETWORK_GRAPH_PROJECTION_PARTITION_NAME,
)
from backend.core.network.projections.layer_scope import (
    GraphLayer,
    graph_layer_scope,
    projection_asset_key,
)
from backend.core.network.projections.materialization import (
    materialize_committed_network_graph_projection,
)
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import owned_by_clause
from backend.models.assets.graph_executions import (
    AssetGraphExecution,
    AssetGraphExecutionStatus,
)
from backend.models.projects.projects import Project
from backend.modules.asset_graph import (
    DynamicPartitionsSpec,
    add_partition_key,
    asset,
    enqueue_asset_execution,
)
from backend.modules.asset_graph.dispatch.drain_after_commit import (
    schedule_asset_graph_drain_after_commit,
)
from backend.modules.asset_graph.dispatch.execution_freshness import aware_datetime
from backend.modules.asset_graph.dispatch.execution_lock import (
    execution_dedupe_key,
    lock_execution_dedupe,
)
from backend.modules.asset_graph.dispatch.pending import remember_pending_trigger
from backend.modules.asset_graph.dispatch.status import DEFAULT_MAX_ATTEMPTS, STALE_RUNNING_TIMEOUT
from backend.modules.asset_graph.runtime.deadline import (
    GraphExecutionDeadline,
    graph_execution_scope,
)
from backend.modules.asset_graph.runtime.runner import RunContext
from backend.modules.object_storage import project_storage_scope

logger = logging.getLogger(__name__)

_APPLICATION_NAME_MAX_LENGTH = 63

NETWORK_GRAPH_PROJECTION_PARTITION_SPEC = DynamicPartitionsSpec(
    name=NETWORK_GRAPH_PROJECTION_PARTITION_NAME,
)


class NetworkGraphProjectionError(Exception):
    """Raised when the projection asset cannot resolve its project partition."""


def _set_graph_application_name(
    session: Session,
    *,
    execution_id: uuid.UUID,
    stage: str,
) -> None:
    """Tag the work connection for pg_stat_activity without leaking it."""
    name = f"graph-projection:{execution_id}:{stage}"[:_APPLICATION_NAME_MAX_LENGTH]
    session.execute(
        text("SELECT set_config('application_name', :name, true)"),
        {"name": name},
    )


def _graph_progress_reporter(
    session: Session,
    *,
    execution_id: uuid.UUID,
    progress: Any,
):
    """Return a reporter that retags the work connection only per stage."""
    tagged_stage: str | None = None

    def report(stage: str, **values: Any) -> None:
        nonlocal tagged_stage
        # A commit clears transaction-local application_name. Forced boundary
        # callbacks are emitted after each graph commit, so retag even when
        # the logical stage did not change; ordinary row callbacks stay one
        # SQL round trip per stage.
        if tagged_stage != stage or values.get("force", False):
            _set_graph_application_name(session, execution_id=execution_id, stage=stage)
            tagged_stage = stage
        progress.report(stage, **values)

    return report


def _resolve_project(context: RunContext) -> Project:
    partition_key = context.partition_key
    if not partition_key:
        raise NetworkGraphProjectionError(
            "network_graph_projection requires a partition_key (Project UUID); got None."
        )
    try:
        project_id = uuid.UUID(partition_key)
    except (ValueError, AttributeError) as exc:
        raise NetworkGraphProjectionError(
            f"network_graph_projection partition_key {partition_key!r} is not a valid UUID."
        ) from exc
    project = context.session.get(Project, project_id)
    if project is None:
        raise NetworkGraphProjectionError(f"Project {project_id} not found.")
    return project


_ASSET_REGISTRATION_KWARGS: dict[str, Any] = {
    "key": NETWORK_GRAPH_PROJECTION_ASSET_KEY,
    "description": (
        "Materializes ontology graph metrics, stable coordinates, and LOD hints "
        "after tabular ontology writes so the network workspace can render via GPU."
    ),
    "group": "network",
    "partitions": NETWORK_GRAPH_PROJECTION_PARTITION_SPEC,
}


# Bound inactivity while allowing a large graph to finish as its work advances.
# Each SQL statement retains its own shorter timeout and cancellation boundary.
NETWORK_GRAPH_PROJECTION_RUN_BUDGET = STALE_RUNNING_TIMEOUT - timedelta(minutes=5)


def materialize_network_graph_projection_asset(*, context: RunContext) -> dict[str, Any]:
    deadline = context.deadline or GraphExecutionDeadline.from_now(
        NETWORK_GRAPH_PROJECTION_RUN_BUDGET.total_seconds(), renew_on_progress=True
    )
    project = _resolve_project(context)
    progress = None
    execution_id = context.metadata.get("asset_graph_execution_id")
    if execution_id:
        from backend.modules.asset_graph.dispatch.progress import GraphProgress

        progress = GraphProgress(uuid.UUID(str(execution_id)), deadline=deadline)
    report = (
        _graph_progress_reporter(
            context.session,
            execution_id=uuid.UUID(str(execution_id)),
            progress=progress,
        )
        if progress is not None
        else None
    )

    with graph_execution_scope(context.session, deadline, progress):
        # project_storage_scope sets the tenant context too, and gives a
        # tenantless project its own storage prefix for the binary cache.
        with project_storage_scope(project.tenant_id, project.id):
            projection = materialize_committed_network_graph_projection(
                context.session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                progress_callback=report,
                deadline=deadline,
            )
    return {
        "projection_id": str(projection.id),
        "project_id": str(project.id),
        "node_count": projection.node_count,
        "edge_count": projection.edge_count,
        "graph_signature": projection.graph_signature,
        "layout_algorithm": projection.layout_algorithm,
    }


def register_network_graph_projection_asset() -> None:
    asset(**_ASSET_REGISTRATION_KWARGS)(materialize_network_graph_projection_asset)
    for layer in (GraphLayer.OPERATIONAL, GraphLayer.ALL):

        def materialize_layer(*, context: RunContext, _layer: GraphLayer = layer) -> dict[str, Any]:
            with graph_layer_scope(_layer):
                return materialize_network_graph_projection_asset(context=context)

        with graph_layer_scope(layer):
            asset(**{**_ASSET_REGISTRATION_KWARGS, "key": projection_asset_key()})(
                materialize_layer
            )


register_network_graph_projection_asset()


def latest_network_projection_execution(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    for_update: bool = False,
) -> AssetGraphExecution | None:
    branch_id = current_project_branch_id()
    stmt = (
        select(AssetGraphExecution)
        .where(col(AssetGraphExecution.asset_key) == projection_asset_key())
        .where(col(AssetGraphExecution.partition_key) == str(project_id))
        .order_by(col(AssetGraphExecution.updated_at).desc(), col(AssetGraphExecution.id).desc())
        .limit(1)
    )
    if tenant_id is None:
        stmt = stmt.where(col(AssetGraphExecution.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(AssetGraphExecution.tenant_id) == tenant_id)
    stmt = stmt.where(owned_by_clause(AssetGraphExecution, branch_id))
    if for_update:
        stmt = stmt.with_for_update()
    return session.exec(stmt).one_or_none()


# How long an operator's cancel of a rebuild holds against the panes polling
# the stale projection. Long enough to read the run they stopped and decide;
# short enough that a cancel is never how a branch stays stale for a month.
READER_REQUEUE_AFTER_CANCEL = timedelta(minutes=15)
#: How long a pane reading a stale or failed projection waits after a rebuild
#: dead-lettered before it re-arms one. A project whose rebuild fails every
#: time costs one attempt cycle per window, not one per poll, and one whose
#: failure was transient recovers without waiting for the next write.
READER_REQUEUE_AFTER_DEAD_LETTER = timedelta(minutes=15)
#: Attempts a reader's re-arm of a dead-lettered rebuild gets. The rebuild
#: already failed every attempt of a full budget; a reader probes once whether
#: the failure was transient, and only a write restores the full budget.
READER_REARM_ATTEMPTS = 1


def _within(at: datetime | None, window: timedelta, now: datetime) -> bool:
    """Whether ``at`` lies within ``window`` of ``now``; an unknown time is not recent."""
    return at is not None and now - aware_datetime(at) < window


#: A write-driven request holds the rebuild back this long for the next write,
#: so a pipeline run's per-step writes land in one rebuild instead of one each.
WRITE_DEBOUNCE = timedelta(seconds=10)
#: The longest a stream of writes may hold one queued rebuild back, measured
#: from the first write of the queue cycle. Writes can delay a rebuild but
#: never starve it.
WRITE_DEBOUNCE_CAP = timedelta(seconds=60)
#: The smallest move of a debounced attempt time worth a row update and a drain.
WRITE_DEBOUNCE_STEP = timedelta(seconds=5)


def _debounce_anchor(execution: AssetGraphExecution) -> datetime | None:
    """The first write-driven request of this queue cycle, if one opened it."""
    anchor = execution.debounce_started_at
    if anchor is None:
        return None
    anchor = aware_datetime(anchor)
    started = execution.last_started_at
    # An anchor older than the last run belongs to an earlier queue cycle.
    if started is not None and anchor < aware_datetime(started):
        return None
    return anchor


def _debounce(session: Session, execution: AssetGraphExecution, now: datetime) -> None:
    """Hold an already queued rebuild back for the next write, up to the cap.

    A reader or an operator that asked for the rebuild in this queue cycle set
    an attempt time no write may delay: the writes coalesce into that run, and
    a write that commits after it reads its inputs re-runs it at closeout.

    The attempt time moves later only in ``WRITE_DEBOUNCE_STEP`` steps, so a burst of
    writes updates the row and sends a timed drain once per step, not once per
    write. Each move sends the drain for the new time, so the last one always
    wakes a worker when the row is due.
    """
    anchor = _debounce_anchor(execution)
    if anchor is None:
        current = aware_datetime(execution.next_attempt_at)
        if current <= now + WRITE_DEBOUNCE:
            # A reader or an operator queued this cycle; it already has a wake.
            if current <= now:
                schedule_asset_graph_drain_after_commit(session)
            return
        # A far retry backoff: the write opens a window and pulls it forward.
        anchor = now
        execution.debounce_started_at = anchor
    due = min(now + WRITE_DEBOUNCE, anchor + WRITE_DEBOUNCE_CAP)
    # A later time moves only by a full step; the cap pulling it earlier always applies.
    if timedelta(0) <= due - aware_datetime(execution.next_attempt_at) < WRITE_DEBOUNCE_STEP:
        return
    execution.next_attempt_at = due
    session.add(execution)
    delay_ms = max(0, ceil((due - now).total_seconds() * 1000))
    schedule_asset_graph_drain_after_commit(session, delay_ms=delay_ms)


def _attempt_now(session: Session, execution: AssetGraphExecution, now: datetime) -> None:
    """Run as soon as possible, keeping an earlier (already due) attempt time.

    Closing the write window also keeps later writes from delaying the run.
    """
    if aware_datetime(execution.next_attempt_at) > now:
        execution.next_attempt_at = now
    execution.debounce_started_at = None
    session.add(execution)
    schedule_asset_graph_drain_after_commit(session)


def enqueue_network_projection_recompute(
    session: Session,
    *,
    project: Project,
    source: str,
    reader_poll: bool = False,
    immediate: bool = False,
    trigger_event_at: datetime | None = None,
) -> AssetGraphExecution:
    """Queue a projection rebuild for ``project``, coalescing with any queued run.

    Three kinds of request:

    - A write (the default) debounces. It pushes ``next_attempt_at`` to
      ``WRITE_DEBOUNCE`` from now, never past ``WRITE_DEBOUNCE_CAP`` from the
      first write of the queue cycle, so a burst of writes is one rebuild. The
      first write queues the row already held back, with one timed drain. A
      write that lands while a build runs is remembered, and the build re-runs
      once it finishes, since it may have read its inputs before the write.
    - ``reader_poll`` marks calls made from read paths (a pane serving a stale
      or missing projection). A reader's enqueue is arm-only: it coalesces
      onto an in-flight execution WITHOUT moving ``next_attempt_at`` (a poll
      loop would otherwise collapse retry backoff to immediate, or hold a
      debounced rebuild back forever), and it decides from an unlocked read
      unless it must requeue. It re-arms a DEAD_LETTER execution only once
      ``READER_REQUEUE_AFTER_DEAD_LETTER`` has passed since it failed, with
      ``READER_REARM_ATTEMPTS`` attempts: a
      project whose rebuild deterministically fails would otherwise be
      re-armed by every poll of one open viewer pane, burning a worker slot
      per poll cycle, while one that never re-armed stayed failed until the
      next write. Readers requeue after SUCCEEDED, and after a CANCELLED run
      older than ``READER_REQUEUE_AFTER_CANCEL``: a cancellation
      is an operator's decision about that run, which must hold while they are
      still looking at it, not a verdict on the rebuild; a branch whose only
      run was cancelled once was otherwise stale forever with a pane spinning
      on it.
    - ``immediate`` is an operator asking for the rebuild now: it pulls a
      later ``next_attempt_at`` forward and is never debounced.

    Typed-value changes need no flag: the value tables record their own
    changes, and the next build rotates the property revision when it finds
    one (``backend/core/network/projections/property_refresh.py``).
    """
    if reader_poll and immediate:
        raise ValueError("A reader poll is not an immediate request")
    write = not reader_poll and not immediate
    now = datetime.now(timezone.utc)
    if write and trigger_event_at is None:
        trigger_event_at = now
    if reader_poll:
        # Most polls find a rebuild already queued or settled: answer those from
        # an unlocked read, so a pane poll never queues behind writers' locks.
        current = latest_network_projection_execution(
            session, project_id=project.id, tenant_id=project.tenant_id
        )
        if current is not None and not _reader_requeues(session, current, now):
            return current
    dedupe_key = execution_dedupe_key(
        projection_asset_key(),
        str(project.id),
        project.tenant_id,
    )
    lock_execution_dedupe(session, dedupe_key)
    existing = latest_network_projection_execution(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        for_update=True,
    )
    if existing is not None and existing.status in _IN_FLIGHT:
        if existing.status == AssetGraphExecutionStatus.RUNNING:
            if write and trigger_event_at is not None:
                remember_pending_trigger(existing, trigger_event_at)
                session.add(existing)
                # Lets the drain reap the run if it went stale.
                schedule_asset_graph_drain_after_commit(session)
        elif write:
            _debounce(session, existing, now)
        elif immediate:
            _attempt_now(session, existing, now)
        else:
            _reader_requeues(session, existing, now)
        return existing
    if reader_poll and existing is not None and not _reader_requeues(session, existing, now):
        return existing
    rearm = (
        reader_poll
        and existing is not None
        and existing.status == AssetGraphExecutionStatus.DEAD_LETTER
    )
    add_partition_key(session, NETWORK_GRAPH_PROJECTION_PARTITION_SPEC, str(project.id))
    execution = enqueue_asset_execution(
        session,
        projection_asset_key(),
        partition_key=str(project.id),
        source=source,
        tenant_id=project.tenant_id,
        now=now,
        not_before=now + WRITE_DEBOUNCE if write else None,
        max_attempts=READER_REARM_ATTEMPTS if rearm else DEFAULT_MAX_ATTEMPTS,
    )
    if write and execution.status == AssetGraphExecutionStatus.QUEUED:
        execution.debounce_started_at = now
        session.add(execution)
    return execution


_IN_FLIGHT = frozenset({"queued", "pending", "running"})


def _reader_requeues(session: Session, execution: AssetGraphExecution, now: datetime) -> bool:
    """Whether a reader's poll should (re)queue the rebuild.

    An in-flight rebuild needs no requeue. A queued one that is already due
    gets a drain in case its wake was lost; one held back already has a timed
    drain. A recent dead letter or cancel holds (``READER_REQUEUE_AFTER_*``).
    """
    if execution.status in _IN_FLIGHT:
        if (
            execution.status != AssetGraphExecutionStatus.RUNNING
            and aware_datetime(execution.next_attempt_at) <= now
        ):
            schedule_asset_graph_drain_after_commit(session)
        return False
    settled_at = execution.last_finished_at
    if execution.status == AssetGraphExecutionStatus.DEAD_LETTER:
        return not _within(
            execution.dead_lettered_at or settled_at, READER_REQUEUE_AFTER_DEAD_LETTER, now
        )
    if execution.status == AssetGraphExecutionStatus.CANCELLED:
        return not _within(
            execution.cancel_requested_at or settled_at, READER_REQUEUE_AFTER_CANCEL, now
        )
    return True


def refresh_network_projection_after_write(
    session: Session,
    *,
    project_id: uuid.UUID,
    source: str,
) -> str | None:
    """Make fresh entity-graph writes render: baseline revision + recompute.

    A write neither sets the head entity-graph revision nor invalidates the
    precomputed projection, so without this new records would stay off the
    graph. Never raises: a refresh problem never fails the write, and callers
    that surface soft errors get its description, which is also logged.
    """
    try:
        # Lazy import: the ontology package imports parts of the asset graph.
        from backend.modules.ontology.active_revision_access import (
            ensure_active_entity_graph_revision,
        )

        project = session.get(Project, project_id)
        if project is None:
            return f"project {project_id} not found"
        ensure_active_entity_graph_revision(session, project)
        # The write time, so a build already running when this write lands is
        # re-run after it finishes instead of absorbing a write it never read.
        enqueue_network_projection_recompute(
            session,
            project=project,
            source=source,
            trigger_event_at=datetime.now(timezone.utc),
        )
        return None
    except Exception as exc:  # noqa: BLE001 - refresh must never fail the write
        logger.warning(
            "network projection refresh failed for project %s", project_id, exc_info=True
        )
        return f"graph refresh: {exc}"


__all__ = [
    "NETWORK_GRAPH_PROJECTION_PARTITION_SPEC",
    "READER_REQUEUE_AFTER_DEAD_LETTER",
    "WRITE_DEBOUNCE",
    "WRITE_DEBOUNCE_CAP",
    "NetworkGraphProjectionError",
    "enqueue_network_projection_recompute",
    "latest_network_projection_execution",
    "materialize_network_graph_projection_asset",
    "refresh_network_projection_after_write",
    "register_network_graph_projection_asset",
]
