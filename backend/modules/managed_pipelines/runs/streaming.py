"""Streaming-run window helpers for managed pipelines."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlmodel import Session

import backend.modules.managed_pipelines.events.service as _events
import backend.modules.managed_pipelines.runs.state as _run_state
from backend.core.db.lock_contention import is_lock_contention
from backend.models.pipelines.definitions import (
    ManagedPipelineDefinition,
    ManagedPipelineTrigger,
)
from backend.models.pipelines.enums import (
    ManagedPipelineRunEventKind,
    ManagedPipelineRunStatus,
    ManagedPipelineTriggerType,
)
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.apply_mapping_runtime import WAITING_PHASE
from backend.modules.managed_pipelines.errors import ManagedPipelineNotFoundError
from backend.modules.managed_pipelines.runs.access_wait import ACCESS_WAIT_PHASE

logger = logging.getLogger(__name__)

_STREAM_DEFAULT_WINDOW_DELAY_SECONDS = 1
_STREAM_MAX_WINDOW_DELAY_SECONDS = 300
_STREAM_MAX_RUN_SECONDS_CAP = 7 * 24 * 60 * 60
_STREAM_MAX_WINDOWS_CAP = 100_000
#: Why a live run ends when its pipeline is edited. The stream trigger starts the
#: next run on the new version; table and connector cursors carry the position.
PIPELINE_CHANGED_REASON = "pipeline changed; the next live run uses the new version"
#: A step put back to pending because another writer held a lock it needed.
#: It runs again on the next advance.
LOCK_WAIT_PHASE = "waiting_for_lock"
#: How soon a run whose step is waiting is advanced again. The run resumes on
#: its own instead of depending on the scheduler's minute tick, which a slow
#: periodic task can hold up for many minutes.
WAITING_RECHECK_SECONDS = 5
#: The phase of a live run between windows, waiting for its next one to be due.
NEXT_WINDOW_PHASE = "waiting_for_next_window"
#: How soon an advance that found another advance of the workflow in progress
#: is tried again.
CONTENDED_RETRY_SECONDS = 2


def is_stream_run(run: ManagedPipelineRun) -> bool:
    return run.trigger_reason == ManagedPipelineTriggerType.STREAM.value


def runtime_limits(
    session: Session,
    run: ManagedPipelineRun,
) -> tuple[int | None, int | None, int]:
    config = _stream_trigger_config(session, run)
    max_run_seconds = _bounded_optional_positive_int(
        config.get("max_run_seconds"),
        maximum=_STREAM_MAX_RUN_SECONDS_CAP,
    )
    max_windows = _bounded_optional_positive_int(
        config.get("max_windows"),
        maximum=_STREAM_MAX_WINDOWS_CAP,
    )
    window_delay_seconds = _bounded_positive_int(
        config.get("window_delay_seconds"),
        default=_STREAM_DEFAULT_WINDOW_DELAY_SECONDS,
        maximum=_STREAM_MAX_WINDOW_DELAY_SECONDS,
    )
    return max_run_seconds, max_windows, window_delay_seconds


def windows_completed(run: ManagedPipelineRun) -> int:
    raw = (run.aggregate_counts or {}).get("stream_windows_completed")
    if isinstance(raw, bool):
        return 0
    if isinstance(raw, int):
        return max(0, raw)
    try:
        return max(0, int(raw or 0))
    except (TypeError, ValueError):
        return 0


def has_failed_or_blocked(run_nodes: dict[str, ManagedPipelineRunNode]) -> bool:
    return any(
        node.status
        in {
            ManagedPipelineRunStatus.FAILED.value,
            ManagedPipelineRunStatus.BLOCKED.value,
            ManagedPipelineRunStatus.CANCELLED.value,
        }
        for node in run_nodes.values()
    )


def window_complete(run_nodes: dict[str, ManagedPipelineRunNode]) -> bool:
    if not run_nodes:
        return False
    return all(
        node.status
        in {
            ManagedPipelineRunStatus.SUCCEEDED.value,
            ManagedPipelineRunStatus.SKIPPED.value,
        }
        for node in run_nodes.values()
    )


def mark_run_succeeded(
    session: Session,
    run: ManagedPipelineRun,
    run_nodes: dict[str, ManagedPipelineRunNode],
    *,
    now: datetime,
    reason: str,
) -> None:
    counts = dict(run.aggregate_counts or {})
    counts["stream_phase"] = "complete"
    counts["stream_terminal_reason"] = reason
    counts["stream_completed_at"] = now.isoformat()
    run.aggregate_counts = counts
    previous = _run_state.status_snapshot(run_nodes)
    for node in run_nodes.values():
        if node.status not in _run_state.OPEN_RUN_NODE_STATUSES:
            continue
        _run_state.mark_node_skipped(node, now=now, reason=reason)
        session.add(node)
    project = session.get(Project, run.project_id)
    if project is None:
        raise ManagedPipelineNotFoundError("pipeline project not found")
    from backend.modules.managed_pipelines.runs.node_dispatch import seal_engine_skips

    seal_engine_skips(session, project=project, run_nodes=run_nodes, previous_statuses=previous)


def prepare_next_window(
    session: Session,
    run: ManagedPipelineRun,
    run_nodes: dict[str, ManagedPipelineRunNode],
    *,
    now: datetime,
    window_delay_seconds: int,
) -> bool:
    if has_failed_or_blocked(run_nodes) or not window_complete(run_nodes):
        return False

    window_delay_seconds = max(_STREAM_DEFAULT_WINDOW_DELAY_SECONDS, window_delay_seconds)
    completed = windows_completed(run) + 1
    next_due_at = now + timedelta(seconds=window_delay_seconds)
    counts = dict(run.aggregate_counts or {})
    counts.update(
        {
            "stream_phase": NEXT_WINDOW_PHASE,
            "stream_windows_completed": completed,
            "stream_last_checkpoint_at": now.isoformat(),
            "stream_next_window_due_at": next_due_at.isoformat(),
            "stream_window_delay_seconds": window_delay_seconds,
        }
    )
    run.aggregate_counts = counts
    run.status = ManagedPipelineRunStatus.RUNNING.value
    run.completed_at = None
    run.updated_at = now
    session.add(run)
    _events.emit_run_event(
        session,
        run,
        kind=ManagedPipelineRunEventKind.NODE_PROGRESS.value,
        payload={
            "phase": NEXT_WINDOW_PHASE,
            "phase_label": "Waiting for next live window",
            "message": f"Completed live window {completed}; next window is queued.",
            "counts": counts,
        },
        now=now,
    )

    for node in run_nodes.values():
        node.status = ManagedPipelineRunStatus.PENDING.value
        node.started_at = None
        node.completed_at = None
        node.skipped_reason = None
        node.error_samples = []
        node.counts = {
            **dict(node.counts or {}),
            "stream_phase": "queued_next_window",
            "stream_window": completed + 1,
            "stream_next_window_due_at": next_due_at.isoformat(),
        }
        session.add(node)
    return True


def finish_advance(
    session: Session,
    run: ManagedPipelineRun,
    run_nodes: dict[str, ManagedPipelineRunNode],
    *,
    actor_id: uuid.UUID | None,
    now: datetime,
) -> bool:
    """Close one advance of a live run.

    Returns True when the next window was queued and the run stays open as it
    is. Returns False when the caller should finalize: the run reached its
    configured limit, failed, or is mid-window. A window whose step is waiting
    (for an ontology build, or for a lock another writer holds) is advanced
    again shortly.
    """

    if window_complete(run_nodes) and not has_failed_or_blocked(run_nodes):
        completed = windows_completed(run) + 1
        terminal_reason = reached_terminal_limit(session, run, now=now, completed_windows=completed)
        if terminal_reason is not None:
            run.aggregate_counts = {
                **dict(run.aggregate_counts or {}),
                "stream_windows_completed": completed,
            }
            mark_run_succeeded(session, run, run_nodes, now=now, reason=terminal_reason)
            return False
    _max_seconds, _max_windows, delay = runtime_limits(session, run)
    if prepare_next_window(session, run, run_nodes, now=now, window_delay_seconds=delay):
        session.flush()
        enqueue_next_advance(run, actor_id, delay_seconds=delay)
        return True
    if not has_failed_or_blocked(run_nodes) and _has_waiting_step(run_nodes):
        run.aggregate_counts = {
            **dict(run.aggregate_counts or {}),
            "stream_next_window_due_at": (
                now + timedelta(seconds=WAITING_RECHECK_SECONDS)
            ).isoformat(),
        }
        session.add(run)
        enqueue_next_advance(run, actor_id, delay_seconds=WAITING_RECHECK_SECONDS)
    return False


def defer_contended_node(run_node: ManagedPipelineRunNode, exc: BaseException) -> bool:
    """Put a step back to pending when it lost a lock race.

    The step's savepoint has already rolled back everything it wrote,
    including its table read cursor, so the next attempt reads the same rows
    again: nothing is lost and nothing is applied twice. The attempt is
    returned because the step never ran. Returns False, changing nothing, for
    any other error.
    """

    if not is_lock_contention(exc):
        return False
    _run_state.defer_node(
        run_node,
        {
            "phase": LOCK_WAIT_PHASE,
            "phase_label": "Waiting for another writer to finish",
            # The server's reason only: the full error carries the statement and
            # its parameters (row values), which do not belong in run progress.
            "detail": _run_state.redacted_message(_server_reason(exc)),
        },
    )
    return True


def _server_reason(exc: BaseException) -> str:
    original = getattr(exc, "orig", None) or exc
    first_line = (str(original).splitlines() or [""])[0]
    return f"{type(original).__name__}: {first_line}"


def _has_waiting_step(run_nodes: dict[str, ManagedPipelineRunNode]) -> bool:
    return any(
        node.status in _run_state.OPEN_RUN_NODE_STATUSES
        and (node.counts or {}).get("phase")
        in {WAITING_PHASE, LOCK_WAIT_PHASE, ACCESS_WAIT_PHASE}
        for node in run_nodes.values()
    )


def stream_position(run: ManagedPipelineRun) -> dict[str, Any]:
    """The live window counters and next due time recorded on the run."""
    return {
        key: value
        for key, value in (run.aggregate_counts or {}).items()
        if key.startswith("stream_")
    }


def waiting_for_next_window(run: ManagedPipelineRun, now: datetime) -> bool:
    if not is_stream_run(run):
        return False
    raw_due = (run.aggregate_counts or {}).get("stream_next_window_due_at")
    if not isinstance(raw_due, str) or not raw_due:
        return False
    try:
        due = datetime.fromisoformat(raw_due)
    except ValueError:
        return False
    if due.tzinfo is None:
        due = due.replace(tzinfo=timezone.utc)
    else:
        due = due.astimezone(timezone.utc)
    return now < due


def reached_terminal_limit(
    session: Session,
    run: ManagedPipelineRun,
    *,
    now: datetime,
    completed_windows: int | None = None,
) -> str | None:
    definition = session.get(ManagedPipelineDefinition, run.definition_id)
    if definition is not None and definition.active_version != run.definition_version:
        return PIPELINE_CHANGED_REASON
    max_run_seconds, max_windows, _delay = runtime_limits(session, run)
    if max_run_seconds is not None and _elapsed_seconds(run, now) >= max_run_seconds:
        return "configured live duration elapsed"
    windows = windows_completed(run) if completed_windows is None else completed_windows
    if max_windows is not None and windows >= max_windows:
        return "configured live window count reached"
    return None


def enqueue_next_advance(
    run: ManagedPipelineRun,
    actor_id: uuid.UUID | None,
    *,
    delay_seconds: int = _STREAM_DEFAULT_WINDOW_DELAY_SECONDS,
) -> None:
    try:
        from backend.workers.managed_pipelines import enqueue_managed_pipeline_advance

        enqueue_managed_pipeline_advance(
            run_id=run.id,
            actor_id=actor_id or run.actor_id,
            tenant_id=run.tenant_id,
            delay_seconds=delay_seconds,
        )
    except Exception:
        logger.debug(
            "Failed to enqueue next live pipeline window for run=%s; "
            "scheduler nudge remains fallback",
            run.id,
            exc_info=True,
        )


def _stream_trigger_config(
    session: Session,
    run: ManagedPipelineRun,
) -> dict[str, Any]:
    if run.trigger_id is None:
        return {}
    trigger = session.get(ManagedPipelineTrigger, run.trigger_id)
    if trigger is None:
        return {}
    return dict(trigger.config or {})


def _bounded_optional_positive_int(
    value: Any,
    *,
    maximum: int,
) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    if parsed <= 0:
        return None
    return min(parsed, maximum)


def _bounded_positive_int(
    value: Any,
    *,
    default: int,
    maximum: int,
) -> int:
    if isinstance(value, bool):
        return default
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    if parsed <= 0:
        return default
    return min(parsed, maximum)


def _elapsed_seconds(run: ManagedPipelineRun, now: datetime) -> float:
    started_at = run.started_at or run.created_at
    if started_at.tzinfo is None:
        started_at = started_at.replace(tzinfo=timezone.utc)
    else:
        started_at = started_at.astimezone(timezone.utc)
    return (now - started_at).total_seconds()
