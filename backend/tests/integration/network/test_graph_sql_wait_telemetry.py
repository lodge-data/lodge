"""Real PostgreSQL cursor and error paths must retain their elapsed waits."""

from __future__ import annotations

import uuid

import numpy as np
import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.network.projections.layout import scale_sql
from backend.models.assets.graph_executions import AssetGraphExecution
from backend.modules.asset_graph.dispatch.progress import GraphProgress
from backend.modules.asset_graph.runtime import deadline as runtime


@pytest.fixture
def db_session(engine):
    """Use real commits so progress uses an independent transaction."""
    with Session(engine) as session:
        yield session
        session.rollback()


def _progress(db_session: Session, *, seconds: float = 30) -> GraphProgress:
    execution = AssetGraphExecution(
        asset_key="network_graph_projection", dedupe_key=str(uuid.uuid4()), status="running"
    )
    db_session.add(execution)
    db_session.commit()
    return GraphProgress(
        execution.id,
        session_factory=lambda: Session(db_session.get_bind()),
        deadline=runtime.GraphExecutionDeadline.from_now(seconds),
    )


def _persisted(db_session: Session, progress: GraphProgress) -> dict:
    db_session.rollback()
    db_session.expire_all()
    execution = db_session.get(AssetGraphExecution, progress.execution_id)
    assert execution is not None
    return execution.telemetry


@pytest.mark.parametrize("fail_during_fetch", [False, True])
def test_layout_reader_records_real_initial_and_batch_fetch_waits(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, fail_during_fetch: bool
) -> None:
    progress = _progress(db_session)
    monkeypatch.setattr(scale_sql, "_LAYOUT_EDGE_READ_CHUNK_ROWS", 1)
    if fail_during_fetch:
        monkeypatch.setattr(runtime, "GRAPH_STATEMENT_TIMEOUT_MS", 30)
        delay = "CASE WHEN value=1 THEN 0 ELSE 0.2 END"
    else:
        delay = "0.04 + value*0"
    monkeypatch.setattr(
        scale_sql,
        "_EDGE_SQL",
        text(
            "SELECT value,value+1 FROM generate_series(1,2) AS value "
            f"CROSS JOIN LATERAL (SELECT pg_sleep({delay})) AS pause"
        ),
    )
    try:
        with runtime.graph_execution_scope(db_session, progress.deadline, progress):
            edges = scale_sql.read_layout_edges(db_session, projection_id=uuid.uuid4())
        assert not fail_during_fetch
        np.testing.assert_array_equal(edges, [[1, 2], [2, 3]])
        progress.report("done", force=True)
    except runtime.GraphStatementTimeout:
        assert fail_during_fetch
    telemetry = _persisted(db_session, progress)
    statement = next(s for s in telemetry["statements"] if s["stage"] == "layout_edge_read")
    # A successful open prefetches the first 40ms row inside session.execute;
    # explicit fetchmany only sees the second. Both waits must be present.
    assert statement["fetch_db_wait_seconds"] >= (0.025 if fail_during_fetch else 0.07)
    assert statement["execute_db_wait_seconds"] < statement["fetch_db_wait_seconds"]
    assert telemetry["stages"]["layout_edge_read"]["seconds"] >= statement["fetch_db_wait_seconds"]


@pytest.mark.parametrize("expires", [False, True])
def test_failed_sql_wait_and_stage_elapsed_are_persisted_after_error(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, expires: bool
) -> None:
    progress = _progress(db_session, seconds=0.08 if expires else 30)
    monkeypatch.setattr(runtime, "GRAPH_STATEMENT_TIMEOUT_MS", 30 if not expires else 1000)
    expected = runtime.GraphExecutionDeadlineExceeded if expires else runtime.GraphStatementTimeout
    with pytest.raises(expected):
        with runtime.graph_execution_scope(db_session, progress.deadline, progress):
            with runtime.graph_sql_stage("failed_statement"):
                db_session.execute(text("SELECT pg_sleep(1)"))
    telemetry = _persisted(db_session, progress)
    statement = next(s for s in telemetry["statements"] if s["stage"] == "failed_statement")
    assert statement["execute_db_wait_seconds"] >= 0.02
    assert statement["fetch_db_wait_seconds"] == 0
    assert telemetry["stages"]["failed_statement"]["seconds"] >= 0.02
    assert telemetry["stages"]["failed_statement"]["db_wait_seconds"] == pytest.approx(
        statement["execute_db_wait_seconds"]
    )


def test_failure_publication_cannot_replace_original_exception(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Progress:
        def report(self, _stage: str, **kwargs: object) -> None:
            if kwargs.get("force"):
                raise RuntimeError("telemetry unavailable")

    token = runtime._ACTIVE_PROGRESS.set(Progress())
    try:
        with pytest.raises(ValueError, match="original work failed"):
            with runtime.graph_sql_stage("failed_work"):
                raise ValueError("original work failed")
    finally:
        runtime._ACTIVE_PROGRESS.reset(token)


def test_cursor_error_callback_does_not_repeat_completed_execute_wait(monkeypatch):
    from types import SimpleNamespace

    waits = []
    context = SimpleNamespace(
        _lodge_graph_sql_started=10, _lodge_graph_sql_record=SimpleNamespace(execute=waits.append)
    )
    monkeypatch.setattr(runtime.time, "perf_counter", lambda: 12)
    runtime._after_cursor_execute(None, None, "", None, context, False)
    runtime._handle_cursor_error(SimpleNamespace(execution_context=context))
    assert waits == [2]


def test_failed_partial_read_keeps_current_counts(db_session: Session, monkeypatch):
    progress = _progress(db_session)
    monkeypatch.setattr(runtime, "GRAPH_STATEMENT_TIMEOUT_MS", 30)
    with pytest.raises(runtime.GraphStatementTimeout):
        with runtime.graph_execution_scope(db_session, progress.deadline, progress):
            with runtime.graph_sql_stage("binary_edge_read"):
                progress.report("binary_edge_read", items=4096, total=10000, force=True)
                db_session.execute(text("SELECT pg_sleep(1)"))
    telemetry = _persisted(db_session, progress)
    execution = db_session.get(AssetGraphExecution, progress.execution_id)
    assert execution.stage == "binary_edge_read"
    assert execution.rows_processed == 4096
    assert execution.rows_total == 10000
    assert telemetry["stages"]["binary_edge_read"]["seconds"] >= 0.025
