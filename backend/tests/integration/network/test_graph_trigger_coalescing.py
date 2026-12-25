"""PostgreSQL concurrency contracts for graph execution triggers."""

from __future__ import annotations

import threading
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import Engine, text
from sqlmodel import Session, col, select

from backend.core.network.projections import NETWORK_GRAPH_PROJECTION_ASSET_KEY
from backend.models.access.users import User
from backend.models.assets.graph_executions import (
    AssetGraphExecution,
    AssetGraphExecutionStatus,
)
from backend.models.projects.projects import Project
from backend.modules.asset_graph.assets.network_graph_projection import (
    enqueue_network_projection_recompute,
)
from backend.modules.asset_graph.dispatch.execution_lock import (
    execution_dedupe_key,
    lock_execution_dedupe,
)
from backend.modules.asset_graph.dispatch.pending import (
    promote_pending_trigger,
    remember_pending_trigger,
)
from backend.modules.asset_graph.dispatch.retry import drain_retry_queue
from backend.modules.asset_graph.dispatch.single import enqueue_asset_execution
from backend.modules.asset_graph.dispatch.status import (
    defer_sensor_execution,
    mark_execution_running,
)
from backend.modules.asset_graph.runtime.deadline import (
    GraphExecutionDeadline,
    graph_execution_scope,
)
from backend.modules.asset_graph.runtime.runner import (
    AssetRunResult,
    MaterializationRunResult,
    RunStatus,
)
from backend.modules.asset_graph.sensors import SensorDispatchRequest


def test_deadline_timeout_setup_does_not_consume_streaming_cursor(engine: Engine) -> None:
    with Session(engine) as session:
        with graph_execution_scope(session, GraphExecutionDeadline.from_now(seconds=30)):
            first = session.execute(
                text("SELECT value FROM generate_series(1, 3) AS value").execution_options(
                    stream_results=True,
                    max_row_buffer=1,
                )
            )
            assert [row.value for row in first.fetchmany(2)] == [1, 2]
            assert [row.value for row in first.fetchmany(2)] == [3]
            second = session.execute(
                text("SELECT value FROM generate_series(4, 5) AS value").execution_options(
                    stream_results=True,
                    max_row_buffer=1,
                )
            )
            assert [row.value for row in second] == [4, 5]


def test_concurrent_missing_execution_enqueue_returns_one_row(engine: Engine) -> None:
    tenant_id = uuid.uuid4()
    first_flushed = threading.Event()
    release_first = threading.Event()
    second_finished = threading.Event()
    execution_ids: list[uuid.UUID] = []
    errors: list[BaseException] = []

    def first() -> None:
        try:
            with Session(engine) as session:
                row = enqueue_asset_execution(
                    session,
                    NETWORK_GRAPH_PROJECTION_ASSET_KEY,
                    tenant_id=tenant_id,
                )
                session.flush()
                execution_ids.append(row.id)
                first_flushed.set()
                assert release_first.wait(timeout=10)
                session.commit()
        except BaseException as exc:  # pragma: no cover - asserted below
            errors.append(exc)
            first_flushed.set()

    def second() -> None:
        try:
            assert first_flushed.wait(timeout=10)
            with Session(engine) as session:
                row = enqueue_asset_execution(
                    session,
                    NETWORK_GRAPH_PROJECTION_ASSET_KEY,
                    tenant_id=tenant_id,
                )
                execution_ids.append(row.id)
                session.commit()
        except BaseException as exc:  # pragma: no cover - asserted below
            errors.append(exc)
        finally:
            second_finished.set()

    first_thread = threading.Thread(target=first)
    second_thread = threading.Thread(target=second)
    first_thread.start()
    second_thread.start()
    assert first_flushed.wait(timeout=10)
    assert not second_finished.wait(timeout=0.2)
    release_first.set()
    first_thread.join(timeout=10)
    second_thread.join(timeout=10)

    assert errors == []
    assert len(execution_ids) == 2
    assert execution_ids[0] == execution_ids[1]
    with Session(engine) as session:
        rows = session.exec(
            select(AssetGraphExecution).where(
                col(AssetGraphExecution.tenant_id) == tenant_id,
                col(AssetGraphExecution.asset_key) == NETWORK_GRAPH_PROJECTION_ASSET_KEY,
            )
        ).all()
        assert len(rows) == 1
        session.delete(rows[0])
        session.commit()


def test_pending_trigger_survives_stale_progress_and_cached_closeout(engine: Engine) -> None:
    now = datetime.now(timezone.utc)
    row_id = uuid.uuid4()
    with Session(engine) as setup:
        setup.add(
            AssetGraphExecution(
                id=row_id,
                asset_key=NETWORK_GRAPH_PROJECTION_ASSET_KEY,
                dedupe_key=f"race-{row_id}",
                status=AssetGraphExecutionStatus.RUNNING,
                next_attempt_at=now + timedelta(minutes=5),
                telemetry={"stages": {}},
            )
        )
        setup.commit()

    with Session(engine) as stale_progress, Session(engine) as stale_closeout:
        progress_row = stale_progress.get(AssetGraphExecution, row_id)
        closeout_row = stale_closeout.get(AssetGraphExecution, row_id)
        assert progress_row is not None
        assert closeout_row is not None

        with Session(engine) as trigger:
            trigger_row = trigger.exec(
                select(AssetGraphExecution)
                .where(AssetGraphExecution.id == row_id)
                .with_for_update()
            ).one()
            remember_pending_trigger(trigger_row, now)
            trigger.add(trigger_row)
            trigger.commit()

        progress_row.telemetry = {"stages": {"layout": {"items": 10}}}
        stale_progress.add(progress_row)
        stale_progress.commit()

        closeout_row.status = AssetGraphExecutionStatus.SUCCEEDED
        stale_closeout.add(closeout_row)
        assert promote_pending_trigger(stale_closeout, row=closeout_row, now=now) is True
        stale_closeout.commit()

    with Session(engine) as verify:
        row = verify.get(AssetGraphExecution, row_id)
        assert row is not None
        assert row.status == AssetGraphExecutionStatus.QUEUED
        assert row.pending_trigger_event_at is None
        assert row.next_attempt_at.replace(tzinfo=timezone.utc) == now
        assert row.telemetry == {"stages": {"layout": {"items": 10}}}
        verify.delete(row)
        verify.commit()


def test_network_trigger_coalesces_before_or_after_graph_closeout(
    db_session: Session, project: Project
) -> None:
    first_trigger_at = datetime.now(timezone.utc)
    execution = enqueue_network_projection_recompute(
        db_session,
        project=project,
        source="initial",
    )
    execution.status = AssetGraphExecutionStatus.RUNNING
    db_session.add(execution)
    db_session.commit()

    enqueue_network_projection_recompute(
        db_session,
        project=project,
        source="materialization",
        trigger_event_at=first_trigger_at,
    )
    db_session.commit()
    db_session.refresh(execution)
    assert execution.pending_trigger_event_at == first_trigger_at

    execution.status = AssetGraphExecutionStatus.SUCCEEDED
    db_session.add(execution)
    assert promote_pending_trigger(db_session, row=execution, now=first_trigger_at) is True
    db_session.commit()
    db_session.refresh(execution)
    assert execution.status == AssetGraphExecutionStatus.QUEUED
    assert execution.pending_trigger_event_at is None

    # The opposite ordering is terminal closeout first, then the materialization
    # trigger. The same unique execution row is re-armed immediately.
    execution.status = AssetGraphExecutionStatus.SUCCEEDED
    db_session.add(execution)
    db_session.commit()
    second_trigger_at = first_trigger_at + timedelta(seconds=1)
    queued = enqueue_network_projection_recompute(
        db_session,
        project=project,
        source="materialization",
        trigger_event_at=second_trigger_at,
    )
    db_session.commit()
    assert queued.id == execution.id
    assert queued.status == AssetGraphExecutionStatus.QUEUED


def test_trigger_row_lock_orders_with_concurrent_graph_closeout(
    engine: Engine,
) -> None:
    """A trigger that read RUNNING cannot land after an unseen closeout."""
    now = datetime.now(timezone.utc)
    owner_id = uuid.uuid4()
    project_id = uuid.uuid4()
    with Session(engine) as setup:
        setup.add(
            User(
                id=owner_id,
                email=f"graph-trigger-{uuid.uuid4()}@test.local",
                display_name="Graph trigger lock test",
            )
        )
        project_row = Project(
            id=project_id,
            tenant_id=None,
            name=f"Graph trigger {uuid.uuid4()}",
            owner_id=owner_id,
        )
        setup.add(project_row)
        setup.flush()
        execution = enqueue_network_projection_recompute(
            setup,
            project=project_row,
            source="initial",
        )
        execution.status = AssetGraphExecutionStatus.RUNNING
        setup.add(execution)
        setup.commit()
        execution_id = execution.id

    closeout_loaded = threading.Event()
    start_closeout = threading.Event()
    trigger_locked = threading.Event()
    release_trigger = threading.Event()
    closeout_finished = threading.Event()
    errors: list[BaseException] = []

    def closeout() -> None:
        try:
            with Session(engine) as session:
                row = session.get(AssetGraphExecution, execution_id)
                assert row is not None
                closeout_loaded.set()
                assert start_closeout.wait(timeout=10)
                row.status = AssetGraphExecutionStatus.SUCCEEDED
                session.add(row)
                assert promote_pending_trigger(session, row=row, now=now) is True
                session.commit()
        except BaseException as exc:  # pragma: no cover - asserted below
            errors.append(exc)
        finally:
            closeout_finished.set()

    def trigger() -> None:
        try:
            assert closeout_loaded.wait(timeout=10)
            with Session(engine) as session:
                project_row = session.get(Project, project_id)
                assert project_row is not None
                row = enqueue_network_projection_recompute(
                    session,
                    project=project_row,
                    source="materialization",
                    trigger_event_at=now,
                )
                assert row.status == AssetGraphExecutionStatus.RUNNING
                trigger_locked.set()
                assert release_trigger.wait(timeout=10)
                session.commit()
        except BaseException as exc:  # pragma: no cover - asserted below
            errors.append(exc)
            trigger_locked.set()

    closeout_thread = threading.Thread(target=closeout)
    trigger_thread = threading.Thread(target=trigger)
    closeout_thread.start()
    trigger_thread.start()
    assert trigger_locked.wait(timeout=10)
    start_closeout.set()
    assert not closeout_finished.wait(timeout=0.2)
    release_trigger.set()
    trigger_thread.join(timeout=10)
    closeout_thread.join(timeout=10)

    assert errors == []
    with Session(engine) as verify:
        row = verify.get(AssetGraphExecution, execution_id)
        assert row is not None
        assert row.status == AssetGraphExecutionStatus.QUEUED
        assert row.pending_trigger_event_at is None
        verify.delete(row)
        verify.commit()
        project_row = verify.get(Project, project_id)
        owner_row = verify.get(User, owner_id)
        assert project_row is not None
        assert owner_row is not None
        verify.delete(project_row)
        verify.commit()
        verify.delete(owner_row)
        verify.commit()


def test_pending_marker_is_consumed_by_rearm_and_attempt_start(
    db_session: Session,
    monkeypatch,
) -> None:
    now = datetime.now(timezone.utc)
    row = enqueue_asset_execution(
        db_session,
        NETWORK_GRAPH_PROJECTION_ASSET_KEY,
        now=now,
    )
    row.status = AssetGraphExecutionStatus.SUCCEEDED
    row.pending_trigger_event_at = now - timedelta(seconds=1)
    db_session.add(row)
    db_session.commit()

    rearmed = enqueue_asset_execution(
        db_session,
        NETWORK_GRAPH_PROJECTION_ASSET_KEY,
        now=now,
    )
    assert rearmed.id == row.id
    assert rearmed.pending_trigger_event_at is None
    rearmed.pending_trigger_event_at = now
    db_session.add(rearmed)
    db_session.commit()

    running = mark_execution_running(
        db_session,
        req=SensorDispatchRequest(asset_key=NETWORK_GRAPH_PROJECTION_ASSET_KEY),
        source="sensor",
        now=now,
        tenant_id=None,
    )
    assert running.id == rearmed.id
    assert running.pending_trigger_event_at is None
    running.status = AssetGraphExecutionStatus.QUEUED
    running.pending_trigger_event_at = now
    running.next_attempt_at = now
    db_session.add(running)
    db_session.commit()

    def dispatch(session, asset_key, **_kwargs):
        running = session.get(AssetGraphExecution, rearmed.id)
        assert running is not None
        assert running.status == AssetGraphExecutionStatus.RUNNING
        assert running.pending_trigger_event_at is None
        return MaterializationRunResult(
            per_asset=(AssetRunResult(key=asset_key, status=RunStatus.SUCCESS, duration_ms=1),),
        )

    monkeypatch.setattr(
        "backend.modules.asset_graph.dispatch.retry.dispatch_single_asset",
        dispatch,
    )
    monkeypatch.setattr(
        "backend.modules.asset_graph.dispatch.retry.run_post_execution_ontology_audits",
        lambda *_args, **_kwargs: None,
    )
    assert len(drain_retry_queue(db_session, now=now, limit=1)) == 1
    db_session.refresh(rearmed)
    assert rearmed.status == AssetGraphExecutionStatus.SUCCEEDED
    assert rearmed.pending_trigger_event_at is None


def test_sensor_and_direct_enqueue_use_advisory_before_row_lock(engine: Engine) -> None:
    now = datetime.now(timezone.utc)
    req = SensorDispatchRequest(asset_key="tabular_ontology")
    dedupe_key = execution_dedupe_key(req.asset_key, req.partition_key, None)
    with Session(engine) as setup:
        row = AssetGraphExecution(
            asset_key=req.asset_key,
            dedupe_key=dedupe_key,
            status=AssetGraphExecutionStatus.SUCCEEDED,
            next_attempt_at=now,
        )
        setup.add(row)
        setup.commit()
        row_id = row.id

    direct_has_advisory = threading.Event()
    release_direct = threading.Event()
    sensor_started = threading.Event()
    sensor_finished = threading.Event()
    errors: list[BaseException] = []

    def direct() -> None:
        try:
            with Session(engine) as session:
                lock_execution_dedupe(session, dedupe_key)
                direct_has_advisory.set()
                assert release_direct.wait(timeout=10)
                session.exec(
                    select(AssetGraphExecution)
                    .where(col(AssetGraphExecution.id) == row_id)
                    .with_for_update()
                ).one()
                session.commit()
        except BaseException as exc:  # pragma: no cover - asserted below
            errors.append(exc)
            direct_has_advisory.set()

    def sensor() -> None:
        try:
            assert direct_has_advisory.wait(timeout=10)
            with Session(engine) as session:
                sensor_started.set()
                defer_sensor_execution(
                    session,
                    req=req,
                    now=now,
                    tenant_id=None,
                    event_emitted_at=now + timedelta(seconds=1),
                )
                session.commit()
        except BaseException as exc:  # pragma: no cover - asserted below
            errors.append(exc)
        finally:
            sensor_finished.set()

    direct_thread = threading.Thread(target=direct)
    sensor_thread = threading.Thread(target=sensor)
    direct_thread.start()
    sensor_thread.start()
    assert sensor_started.wait(timeout=10)
    assert not sensor_finished.wait(timeout=0.2)

    # If sensor took row->advisory, this NOWAIT lock would fail while it was
    # parked behind direct's advisory lock. It succeeds because sensor is
    # blocked before touching the row.
    with Session(engine) as verifier:
        verifier.exec(
            select(AssetGraphExecution)
            .where(col(AssetGraphExecution.id) == row_id)
            .with_for_update(nowait=True)
        ).one()
        verifier.rollback()

    release_direct.set()
    direct_thread.join(timeout=10)
    sensor_thread.join(timeout=10)
    assert errors == []
    assert not direct_thread.is_alive()
    assert not sensor_thread.is_alive()

    with Session(engine) as cleanup:
        row = cleanup.get(AssetGraphExecution, row_id)
        assert row is not None
        cleanup.delete(row)
        cleanup.commit()
