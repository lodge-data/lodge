"""A live telemetry pipeline keeps its windows moving through ontology builds and lock races.

The scheduled freshness sweep must not see every live mapping as stale and queue
a full rebuild, which would leave the "Map into ontology" step waiting for the
scheduler. An advance that loses a lock race must not fail the whole live run.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlmodel import Session, col, select

import backend.workers.managed_pipelines as pipeline_worker
from backend.core.middleware.principal_context import get_access_principal
from backend.models.pipelines.definitions import ManagedPipelineTrigger
from backend.models.pipelines.enums import ManagedPipelineTriggerType
from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.read_cursors import CONSUMER_OBSERVATION_MAPPING, DataTableReadCursor
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.machine_intake.ingest import process_batch
from backend.modules.managed_pipelines.apply_mapping_runtime import WAITING_PHASE
from backend.modules.managed_pipelines.connector_pipelines.service import (
    ensure_declared_live_pipeline,
)
from backend.modules.managed_pipelines.runs.execution import (
    advance_pipeline_run,
    start_or_reuse_stream_run,
)
from backend.modules.managed_pipelines.runs.streaming import (
    LOCK_WAIT_PHASE,
    WAITING_RECHECK_SECONDS,
)
from backend.modules.ontology.observations.positional import active_mapping
from backend.modules.ontology.tabular_mapping.materialization.freshness import (
    plan_project_tabular_materialization_refresh,
    project_active_mapping_materialization_freshness,
)
from backend.tests.integration.pipelines.machine_intake_helpers import (
    LiveWindows,
    deliveries,
    make_connector,
    recorded_stream,
)
from backend.tests.support.pipeline_actors import pipeline_actor_scope as pipeline_actor_scope

pytestmark = [
    pytest.mark.integration,
    pytest.mark.usefixtures("native_scratch_for_small_tests", "pipeline_actor_scope"),
]


@dataclass
class LiveRun:
    windows: LiveWindows
    run_id: uuid.UUID
    definition_id: uuid.UUID
    tables: list[DataTable]


@pytest.fixture
def advances(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Advance messages the pipeline sends itself, captured instead of brokered."""

    sent: list[dict[str, Any]] = []
    monkeypatch.setattr(
        pipeline_worker, "enqueue_managed_pipeline_advance", lambda **kw: sent.append(kw)
    )
    return sent


def _start_live_run(db_session: Session, session_factory, project: Project) -> LiveRun:
    """A started live run whose source step has read one window into the stream tables."""

    principal = get_access_principal()
    assert principal is not None and principal.kind == "user"
    actor_id = uuid.UUID(principal.principal_id)
    connector, _source, ctx, _token = make_connector(db_session, project)
    windows = LiveWindows(session_factory, ctx)
    process_batch(session_factory, ctx, deliveries(recorded_stream()[:60]))
    windows.read()
    tables = [table for table in windows.tables(db_session).values() if table.row_count]
    assert tables and all(active_mapping(db_session, table) is not None for table in tables)
    definition = ensure_declared_live_pipeline(
        db_session, project=project, connector=connector, actor_id=actor_id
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
        actor_id=actor_id,
    )
    source = _node(db_session, run.id, "read_live_data")
    source.status = "succeeded"
    source.started_at = source.completed_at = datetime.now(timezone.utc)
    source.output_assets = [
        {"asset_kind": "datatable", "asset_id": str(table.id), "display_name": table.display_name}
        for table in tables
    ]
    db_session.add(source)
    db_session.commit()
    return LiveRun(windows=windows, run_id=run.id, definition_id=definition.id, tables=tables)


def _node(db_session: Session, run_id: uuid.UUID, key: str) -> ManagedPipelineRunNode:
    return db_session.exec(
        select(ManagedPipelineRunNode)
        .where(col(ManagedPipelineRunNode.run_id) == run_id)
        .where(col(ManagedPipelineRunNode.node_key) == key)
    ).one()


def _advance(db_session: Session, project: Project, live: LiveRun, now: datetime):
    run = advance_pipeline_run(db_session, project=project, run_id=live.run_id, now=now)
    db_session.commit()
    db_session.refresh(run)
    return run, _node(db_session, live.run_id, "map_into_ontology")


def _recheck_due(run) -> datetime:
    """When the run asked to be advanced again."""
    return datetime.fromisoformat(run.aggregate_counts["stream_next_window_due_at"])


def _cursors(db_session: Session, tables: list[DataTable]) -> dict[uuid.UUID, uuid.UUID | None]:
    rows = db_session.exec(
        select(DataTableReadCursor)
        .where(col(DataTableReadCursor.consumer_kind) == CONSUMER_OBSERVATION_MAPPING)
        .where(col(DataTableReadCursor.datatable_id).in_([table.id for table in tables]))
    ).all()
    return {row.datatable_id: row.transaction_id for row in rows}


def _heads(db_session: Session, tables: list[DataTable]) -> dict[uuid.UUID, uuid.UUID | None]:
    for table in tables:
        db_session.refresh(table)
    return {table.id: table.live_transaction_id for table in tables}


def _queued_build(db_session: Session, project: Project, table: DataTable):
    mapping = active_mapping(db_session, table)
    assert mapping is not None
    build = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint="0" * 64,
        status="queued",
    )
    db_session.add(build)
    db_session.commit()
    return build


def test_the_freshness_sweep_leaves_mappings_a_live_pipeline_applies(
    db_session: Session, session_factory, project: Project, admin_user
) -> None:
    connector, _source, ctx, _token = make_connector(db_session, project)
    windows = LiveWindows(session_factory, ctx)
    records = recorded_stream()
    process_batch(session_factory, ctx, deliveries(records[:60]))
    windows.run(actor_id=admin_user.id)
    # The next window appends rows for machines that already exist: the table
    # head moves past the last full build, as it does every live window.
    process_batch(session_factory, ctx, deliveries(records[60:120]))
    windows.run(actor_id=admin_user.id)

    plan = plan_project_tabular_materialization_refresh(db_session, project=project)
    assert plan["target_mapping_ids"] == []
    freshness = project_active_mapping_materialization_freshness(db_session, project=project)
    assert freshness["live_mappings"] == freshness["active_mappings_scanned"] > 0
    assert freshness["stale_mappings"] == freshness["never_run_mappings"] == 0

    # A cursor no live pipeline has moved for longer than the lease belongs to
    # a pipeline that is gone; the sweep takes the mapping back.
    db_session.execute(
        text(
            "UPDATE datatable_read_cursors SET updated_at = now() - interval '2 hours' "
            "WHERE project_id = :project_id"
        ),
        {"project_id": project.id},
    )
    db_session.commit()
    plan = plan_project_tabular_materialization_refresh(db_session, project=project)
    assert plan["target_mapping_ids"]


def test_an_open_live_run_owns_its_tables_before_its_step_has_applied_them(
    db_session: Session, session_factory, project: Project
) -> None:
    live = _start_live_run(db_session, session_factory, project)
    assert _cursors(db_session, live.tables) == {}

    plan = plan_project_tabular_materialization_refresh(db_session, project=project)
    live_mappings = {str(active_mapping(db_session, table).id) for table in live.tables}
    assert live_mappings.isdisjoint(plan["target_mapping_ids"])


def test_a_window_waiting_for_a_build_rechecks_itself_and_resumes_when_it_ends(
    db_session: Session, session_factory, project: Project, advances: list[dict[str, Any]]
) -> None:
    live = _start_live_run(db_session, session_factory, project)
    build = _queued_build(db_session, project, live.tables[0])
    now = datetime.now(timezone.utc)

    run, step = _advance(db_session, project, live, now)
    assert (step.status, step.counts.get("phase")) == ("running", WAITING_PHASE)
    # The window asks to be advanced again; the scheduler tick is not its only way out.
    assert [message["delay_seconds"] for message in advances] == [WAITING_RECHECK_SECONDS]
    assert advances[0]["run_id"] == live.run_id
    due = _recheck_due(run)
    assert due >= now + timedelta(seconds=WAITING_RECHECK_SECONDS)

    # A duplicate nudge before the recheck is due does nothing and sends nothing.
    _advance(db_session, project, live, now + timedelta(seconds=1))
    assert len(advances) == 1

    # Still building at the recheck: wait again, ask again.
    run, step = _advance(db_session, project, live, due)
    assert step.counts.get("phase") == WAITING_PHASE
    assert len(advances) == 2

    build.status = "completed"
    db_session.add(build)
    db_session.commit()
    run, step = _advance(db_session, project, live, _recheck_due(run))
    assert run.status == "running"
    assert run.aggregate_counts["stream_windows_completed"] == 1
    # The released step ran in that same advance and applied every pending row.
    assert _cursors(db_session, live.tables) == _heads(db_session, live.tables)


def test_a_window_that_loses_a_write_lock_retries_and_applies_its_rows_once(
    db_session: Session,
    session_factory,
    project: Project,
    engine: Engine,
    advances: list[dict[str, Any]],
) -> None:
    live = _start_live_run(db_session, session_factory, project)
    total_rows = sum(int(table.row_count or 0) for table in live.tables)
    db_session.execute(text("SET LOCAL lock_timeout = '300ms'"))
    # Something else, a schema change for example, keeps the window from writing records.
    writer = engine.connect()
    writer.begin()
    writer.execute(text("LOCK TABLE entities IN SHARE ROW EXCLUSIVE MODE NOWAIT"))
    now = datetime.now(timezone.utc)
    try:
        run, step = _advance(db_session, project, live, now)
    finally:
        writer.close()

    assert run.status == "running"
    assert (step.status, step.counts.get("phase")) == ("pending", LOCK_WAIT_PHASE)
    assert "LockNotAvailable" in step.counts["detail"]
    # The reason, not the statement and its row values.
    assert "SELECT" not in step.counts["detail"]
    # Nothing the lost attempt wrote survived it: no cursor moved.
    assert _cursors(db_session, live.tables) == {}
    assert [message["delay_seconds"] for message in advances] == [WAITING_RECHECK_SECONDS]

    db_session.execute(text("SET LOCAL lock_timeout = '15s'"))
    run, step = _advance(db_session, project, live, _recheck_due(run))
    assert run.status == "running"
    assert run.aggregate_counts["stream_windows_completed"] == 1
    assert _cursors(db_session, live.tables) == _heads(db_session, live.tables)
    # Applied once: the retry counted every row of the window exactly one time.
    assert step.counts["rows_applied"] == total_rows
