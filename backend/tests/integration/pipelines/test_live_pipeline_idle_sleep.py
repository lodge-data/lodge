"""A live telemetry run with nothing to read sleeps until intake wakes it.

While its gateway sends nothing, a run must not keep dispatching full connector
syncs: each empty sync reloads settings, writes a pipeline run and records a
completion.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from sqlalchemy import event
from sqlmodel import Session, col, select

import backend.modules.machine_intake.ingest as intake
import backend.modules.managed_pipelines.runs.execution as execution
import backend.workers.managed_pipelines as pipeline_worker
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.pipelines.definitions import ManagedPipelineDefinition, ManagedPipelineTrigger
from backend.models.pipelines.enums import ManagedPipelineRunStatus, ManagedPipelineTriggerType
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.modules.machine_intake.ingest import process_batch
from backend.modules.machine_intake.sources import SourceContext
from backend.modules.managed_pipelines.connector_pipelines.service import (
    ensure_declared_live_pipeline,
)
from backend.modules.managed_pipelines.runs.execution import (
    advance_pipeline_run,
    start_or_reuse_stream_run,
)
from backend.modules.managed_pipelines.runs.stream_idle import (
    IDLE_PHASE,
    IDLE_RECHECK_SECONDS,
    hold_window,
    wake_idle_runs,
)
from backend.modules.managed_pipelines.runs.streaming import (
    NEXT_WINDOW_PHASE,
    PIPELINE_CHANGED_REASON,
)
from backend.tests.integration.pipelines.machine_intake_helpers import (
    LiveWindows,
    deliveries,
    make_connector,
    recorded_stream,
)
from backend.tests.support.pipeline_actors import (  # noqa: F401 - fixture
    pipeline_actor_scope,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.usefixtures("native_scratch_for_small_tests", "pipeline_actor_scope"),
]


@dataclass
class LiveRun:
    ctx: SourceContext
    windows: LiveWindows
    run_id: uuid.UUID
    definition_id: uuid.UUID
    connector_id: uuid.UUID


@pytest.fixture
def advances(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Advance messages sent to the worker, captured instead of brokered."""

    sent: list[dict[str, Any]] = []
    monkeypatch.setattr(
        pipeline_worker, "enqueue_managed_pipeline_advance", lambda **kw: sent.append(kw)
    )
    return sent


def _live_run(db_session: Session, session_factory, project: Project) -> LiveRun:
    """A started live run at a window start, its source having read everything so far."""

    connector, _endpoint, ctx, _token = make_connector(db_session, project)
    windows = LiveWindows(session_factory, ctx)
    process_batch(session_factory, ctx, deliveries(recorded_stream()[:20]))
    windows.read()
    definition = ensure_declared_live_pipeline(
        db_session, project=project, connector=connector, actor_id=project.owner_id
    )
    assert definition is not None
    trigger = db_session.exec(
        select(ManagedPipelineTrigger)
        .where(col(ManagedPipelineTrigger.definition_id) == definition.id)
        .where(col(ManagedPipelineTrigger.trigger_type) == ManagedPipelineTriggerType.STREAM.value)
    ).one()
    run, _created = start_or_reuse_stream_run(
        db_session,
        project=project,
        definition_id=definition.id,
        trigger_id=trigger.id,
        input_fingerprints={"stream_connector_id": str(connector.id)},
    )
    db_session.commit()
    return LiveRun(ctx, windows, run.id, definition.id, connector.id)


def _run(db_session: Session, live: LiveRun) -> ManagedPipelineRun:
    run = db_session.get(ManagedPipelineRun, live.run_id)
    assert run is not None
    db_session.refresh(run)
    return run


def _nodes(db_session: Session, live: LiveRun) -> dict[str, ManagedPipelineRunNode]:
    rows = db_session.exec(
        select(ManagedPipelineRunNode).where(col(ManagedPipelineRunNode.run_id) == live.run_id)
    ).all()
    for row in rows:
        db_session.refresh(row)
    return {row.node_key: row for row in rows}


def _advance(db_session: Session, project: Project, live: LiveRun, now: datetime):
    run = advance_pipeline_run(db_session, project=project, run_id=live.run_id, now=now)
    db_session.commit()
    db_session.refresh(run)
    return run


def _due(run: ManagedPipelineRun) -> datetime:
    return datetime.fromisoformat(run.aggregate_counts["stream_next_window_due_at"])


def _sync_jobs(db_session: Session, live: LiveRun) -> int:
    return len(
        db_session.exec(
            select(IngestionJob).where(col(IngestionJob.connector_id) == live.connector_id)
        ).all()
    )


def _sleep(db_session: Session, project: Project, live: LiveRun) -> datetime:
    now = datetime.now(timezone.utc)
    run = _advance(db_session, project, live, now)
    assert run.aggregate_counts["stream_phase"] == IDLE_PHASE
    return now


def test_a_window_with_nothing_to_read_sleeps_without_syncing(
    db_session: Session, session_factory, project: Project, advances: list[dict[str, Any]]
) -> None:
    live = _live_run(db_session, session_factory, project)
    now = _sleep(db_session, project, live)

    run = _run(db_session, live)
    assert run.status == ManagedPipelineRunStatus.RUNNING.value
    assert _due(run) == now + timedelta(seconds=IDLE_RECHECK_SECONDS)
    assert all(node.status == "pending" for node in _nodes(db_session, live).values())
    assert _sync_jobs(db_session, live) == 0
    assert advances == []

    # A recheck before the due time does nothing at all.
    _advance(db_session, project, live, now + timedelta(seconds=30))
    assert _sync_jobs(db_session, live) == 0
    # At the due time it probes the source again and goes back to sleep.
    rechecked_at = now + timedelta(seconds=IDLE_RECHECK_SECONDS + 1)
    run = _advance(db_session, project, live, rechecked_at)
    assert run.aggregate_counts["stream_phase"] == IDLE_PHASE
    assert _due(run) == rechecked_at + timedelta(seconds=IDLE_RECHECK_SECONDS)
    assert _sync_jobs(db_session, live) == 0


def test_intake_wakes_a_sleeping_run_and_its_window_runs(
    db_session: Session, session_factory, project: Project, advances: list[dict[str, Any]]
) -> None:
    live = _live_run(db_session, session_factory, project)
    _sleep(db_session, project, live)

    process_batch(session_factory, live.ctx, deliveries(recorded_stream()[20:30]))

    assert [message["run_id"] for message in advances] == [live.run_id]
    run = _run(db_session, live)
    assert run.aggregate_counts["stream_phase"] == NEXT_WINDOW_PHASE
    assert _due(run) <= datetime.now(timezone.utc)
    assert (
        hold_window(db_session, run, _nodes(db_session, live), now=datetime.now(timezone.utc))
        is None
    )
    db_session.rollback()


def test_intake_does_not_wake_a_run_that_is_awake(
    db_session: Session, session_factory, project: Project, advances: list[dict[str, Any]]
) -> None:
    live = _live_run(db_session, session_factory, project)

    process_batch(session_factory, live.ctx, deliveries(recorded_stream()[20:30]))

    assert advances == []
    run = _run(db_session, live)
    assert (
        hold_window(db_session, run, _nodes(db_session, live), now=datetime.now(timezone.utc))
        is None
    )
    db_session.rollback()


def test_input_that_lands_while_a_run_falls_asleep_wakes_it(
    db_session: Session,
    session_factory,
    project: Project,
    advances: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    live = _live_run(db_session, session_factory, project)
    _sleep(db_session, project, live)
    # Intake read the run as awake, so it sent no wake.
    monkeypatch.setattr(intake, "_wake_live_runs", lambda *_args: None)
    process_batch(session_factory, live.ctx, deliveries(recorded_stream()[20:30]))
    assert advances == []

    # The advance that put the run to sleep probes again after its commit.
    pipeline_worker._recheck_sleeping_run(db_session, live.run_id)

    assert [message["run_id"] for message in advances] == [live.run_id]
    assert _run(db_session, live).aggregate_counts["stream_phase"] == NEXT_WINDOW_PHASE


def test_the_post_commit_probe_leaves_a_run_asleep_with_nothing_new(
    db_session: Session, session_factory, project: Project, advances: list[dict[str, Any]]
) -> None:
    live = _live_run(db_session, session_factory, project)
    _sleep(db_session, project, live)

    pipeline_worker._recheck_sleeping_run(db_session, live.run_id)

    assert advances == []
    assert _run(db_session, live).aggregate_counts["stream_phase"] == IDLE_PHASE


def test_intake_skips_a_run_another_advance_holds_instead_of_waiting(
    db_session: Session, session_factory, project: Project, advances: list[dict[str, Any]]
) -> None:
    live = _live_run(db_session, session_factory, project)
    _sleep(db_session, project, live)
    statements: list[str] = []

    def _record(_conn, _cursor, statement, *_args) -> None:
        statements.append(statement)

    connection = db_session.connection()
    event.listen(connection, "before_cursor_execute", _record)
    try:
        woken = wake_idle_runs(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            connector_id=live.connector_id,
        )
    finally:
        event.remove(connection, "before_cursor_execute", _record)

    assert woken == 1
    lookups = [sql for sql in statements if "managed_pipeline_runs" in sql and "FOR UPDATE" in sql]
    assert lookups and all("SKIP LOCKED" in sql for sql in lookups)


def test_a_sleeping_run_whose_pipeline_changed_ends_at_its_recheck(
    db_session: Session, session_factory, project: Project, advances: list[dict[str, Any]]
) -> None:
    live = _live_run(db_session, session_factory, project)
    now = _sleep(db_session, project, live)
    definition = db_session.get(ManagedPipelineDefinition, live.definition_id)
    assert definition is not None
    definition.active_version += 1
    db_session.add(definition)
    db_session.commit()

    run = _advance(db_session, project, live, now + timedelta(seconds=IDLE_RECHECK_SECONDS + 1))

    assert run.status == ManagedPipelineRunStatus.SUCCEEDED.value
    assert run.aggregate_counts["stream_terminal_reason"] == PIPELINE_CHANGED_REASON
    assert _sync_jobs(db_session, live) == 0


def test_cancelling_a_sleeping_run_takes_effect_at_once(
    db_session: Session,
    session_factory,
    project: Project,
    advances: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    live = _live_run(db_session, session_factory, project)
    now = _sleep(db_session, project, live)
    monkeypatch.setattr(execution, "is_run_cancel_requested", lambda run_id: True)

    run = _advance(db_session, project, live, now + timedelta(seconds=5))

    assert run.status == ManagedPipelineRunStatus.CANCELLED.value


def test_a_woken_run_keeps_its_configured_window_delay(
    db_session: Session, session_factory, project: Project, advances: list[dict[str, Any]]
) -> None:
    """The window delay coalesces input: waking does not start a window early."""

    live = _live_run(db_session, session_factory, project)
    _sleep(db_session, project, live)
    last_window = datetime.now(timezone.utc)
    run = _run(db_session, live)
    run.aggregate_counts = {
        **run.aggregate_counts,
        "stream_last_checkpoint_at": last_window.isoformat(),
        "stream_window_delay_seconds": 30,
    }
    db_session.add(run)
    db_session.commit()

    process_batch(session_factory, live.ctx, deliveries(recorded_stream()[20:30]))

    run = _run(db_session, live)
    assert _due(run) == last_window + timedelta(seconds=30)
    assert len(advances) == 1 and 28 <= advances[0]["delay_seconds"] <= 30
