"""Sleeping live runs: a live window that would read nothing does not run.

A live run whose stream source can tell that nothing is waiting (see
``backend.core.connectors.sources.pending_input``) sleeps at the start of a
window instead of dispatching a sync that reads nothing, and the source's
intake wakes it when input commits.

No wake is lost. Intake commits the input and then wakes every run it sees
sleeping; an advance that puts a run to sleep commits the sleep and then probes
the source again. Whichever of the two commits second sees the other's commit.
"""

from __future__ import annotations

import math
import uuid
from datetime import datetime, timedelta, timezone
from typing import Literal

from sqlmodel import Session, col, select

from backend.core.connectors.sources.pending_input import pending_input
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines.enums import ManagedPipelineRunStatus, ManagedPipelineTriggerType
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.modules.managed_pipelines.runs.streaming import (
    NEXT_WINDOW_PHASE,
    enqueue_next_advance,
    is_stream_run,
    mark_run_succeeded,
    reached_terminal_limit,
    waiting_for_next_window,
)
from backend.modules.managed_pipelines.runtime.connector_job_lookup import (
    _stream_trigger_connector_id,
)

#: The phase of a live run sleeping until its stream source has input.
IDLE_PHASE = "waiting_for_data"
#: How long a sleeping live run waits before checking its source on its own.
#: Waking on intake is the normal path; this bounds a lost wake (a dropped queue
#: message) and is when a sleeping run notices a duration limit or an edit.
IDLE_RECHECK_SECONDS = 300


def hold_window(
    session: Session,
    run: ManagedPipelineRun,
    run_nodes: dict[str, ManagedPipelineRunNode],
    *,
    now: datetime,
) -> Literal["hold", "end"] | None:
    """Decide whether a live run's advance runs steps now.

    ``"hold"`` when the next window is not due yet, or when the stream source
    has nothing waiting at a window start (the run sleeps until intake wakes
    it); ``"end"`` when the run reached a terminal limit at a window start (the
    caller finalizes it); ``None`` to go on. A source that cannot tell whether
    input is waiting always runs its windows.
    """

    if waiting_for_next_window(run, now):
        return "hold"
    if not is_stream_run(run) or not _at_window_start(run_nodes):
        return None
    terminal_reason = reached_terminal_limit(session, run, now=now)
    if terminal_reason is not None:
        mark_run_succeeded(session, run, run_nodes, now=now, reason=terminal_reason)
        return "end"
    connector = _stream_connector(session, run)
    if connector is None or pending_input(session, connector) is not False:
        return None
    _set_phase(session, run, IDLE_PHASE, due_at=now + timedelta(seconds=IDLE_RECHECK_SECONDS))
    return "hold"


def is_asleep(run: ManagedPipelineRun) -> bool:
    return (run.aggregate_counts or {}).get("stream_phase") == IDLE_PHASE


def wake_idle_runs(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    connector_id: uuid.UUID,
) -> int:
    """Wake the live runs sleeping on ``connector_id``. Call after input commits.

    Locked rows are skipped rather than waited on, so intake never queues
    behind an advance: the advance holding the lock either reads the new input
    itself or, if it puts the run to sleep, probes again after its commit
    (``wake_if_input_arrived``). Returns how many runs were woken.
    """

    runs = list(
        session.exec(
            select(ManagedPipelineRun)
            .where(
                col(ManagedPipelineRun.tenant_id).is_(None)
                if tenant_id is None
                else col(ManagedPipelineRun.tenant_id) == tenant_id
            )
            .where(col(ManagedPipelineRun.status) == ManagedPipelineRunStatus.RUNNING.value)
            .where(col(ManagedPipelineRun.project_id) == project_id)
            .where(
                col(ManagedPipelineRun.trigger_reason) == ManagedPipelineTriggerType.STREAM.value
            )
            .where(
                ManagedPipelineRun.input_fingerprints["stream_connector_id"].as_string()
                == str(connector_id)
            )
            .where(ManagedPipelineRun.aggregate_counts["stream_phase"].as_string() == IDLE_PHASE)
            .with_for_update(skip_locked=True)
        ).all()
    )
    if not runs:
        return 0
    now = datetime.now(timezone.utc)
    due = {run.id: _next_window_due(run, now) for run in runs}
    for run in runs:
        _set_phase(session, run, NEXT_WINDOW_PHASE, due_at=due[run.id])
    session.commit()
    for run in runs:
        delay = math.ceil((due[run.id] - now).total_seconds())
        enqueue_next_advance(run, None, delay_seconds=max(delay, 0))
    return len(runs)


def _next_window_due(run: ManagedPipelineRun, now: datetime) -> datetime:
    """When a woken run's next window may start: its configured window delay
    after the last window, so the delay still coalesces input that arrives
    while the run sleeps. ``now`` before any window has run."""

    counts = run.aggregate_counts or {}
    raw_last, raw_delay = (
        counts.get("stream_last_checkpoint_at"),
        counts.get("stream_window_delay_seconds"),
    )
    if not isinstance(raw_last, str) or not isinstance(raw_delay, int):
        return now
    try:
        last = datetime.fromisoformat(raw_last)
    except ValueError:
        return now
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    return max(now, last + timedelta(seconds=raw_delay))


def wake_if_input_arrived(session: Session, run_id: uuid.UUID) -> None:
    """Run after the advance that put ``run_id`` to sleep commits; wake it if input arrived.

    Intake wakes only runs it sees sleeping. Input that committed after this
    advance probed its source, but before the sleep committed, found the run
    awake and sent no wake; this probe, made after the commit, catches it.
    """

    run = session.get(ManagedPipelineRun, run_id)
    if run is None or not is_asleep(run):
        return
    connector = _stream_connector(session, run)
    if connector is None or pending_input(session, connector) is not True:
        return
    wake_idle_runs(
        session, tenant_id=run.tenant_id, project_id=run.project_id, connector_id=connector.id
    )


def _at_window_start(run_nodes: dict[str, ManagedPipelineRunNode]) -> bool:
    return bool(run_nodes) and all(
        node.status == ManagedPipelineRunStatus.PENDING.value for node in run_nodes.values()
    )


def _set_phase(session: Session, run: ManagedPipelineRun, phase: str, *, due_at: datetime) -> None:
    run.aggregate_counts = {
        **dict(run.aggregate_counts or {}),
        "stream_phase": phase,
        "stream_next_window_due_at": due_at.isoformat(),
    }
    run.updated_at = datetime.now(timezone.utc)
    session.add(run)


def _stream_connector(session: Session, run: ManagedPipelineRun) -> ConnectorConfig | None:
    connector_id = _stream_trigger_connector_id(run)
    if connector_id is None:
        return None
    connector = visible_scoped_row_or_none(session, ConnectorConfig, connector_id)
    if connector is None or connector.project_id != run.project_id:
        return None
    return connector


__all__ = [
    "IDLE_PHASE",
    "IDLE_RECHECK_SECONDS",
    "hold_window",
    "is_asleep",
    "wake_idle_runs",
    "wake_if_input_arrived",
]
