"""A drain claims each planned row only when that row's turn comes."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session

import backend.modules.asset_graph.dispatch.retry as retry
from backend.models.assets.graph_executions import AssetGraphExecution, AssetGraphExecutionStatus
from backend.modules.asset_graph.runtime.runner import MaterializationRunResult

pytestmark = pytest.mark.unit

TENANT = uuid.uuid4()


def _row(age: int) -> AssetGraphExecution:
    return AssetGraphExecution(
        asset_key="timer_cards",
        dedupe_key=f"timer_cards-{uuid.uuid4().hex}",
        source="scheduled",
        tenant_id=TENANT,
        next_attempt_at=datetime.now(timezone.utc) - timedelta(seconds=age),
    )


@pytest.fixture
def rows(db_session: Session) -> list[AssetGraphExecution]:
    first, second = _row(600), _row(500)
    db_session.add_all([first, second])
    db_session.commit()
    return [first, second]


def _record_runs(monkeypatch: pytest.MonkeyPatch, *, during_run=None) -> list[tuple[str, datetime]]:
    runs: list[tuple[str, datetime]] = []

    def fake_dispatch(session, asset_key, *, now, metadata, **kwargs):
        runs.append((metadata["asset_graph_execution_id"], now))
        if during_run is not None:
            during_run(session, len(runs))
        return MaterializationRunResult(per_asset=(), results={})

    monkeypatch.setattr(retry, "dispatch_single_asset", fake_dispatch)
    return runs


def test_each_row_is_stamped_when_its_turn_starts_not_when_the_pass_began(
    db_session: Session, rows: list[AssetGraphExecution], monkeypatch: pytest.MonkeyPatch
) -> None:
    pass_started = datetime.now(timezone.utc)
    first_finished = pass_started + timedelta(minutes=11)
    clock = iter([pass_started, first_finished, first_finished, first_finished])
    monkeypatch.setattr(retry, "utcnow", lambda: next(clock, first_finished))
    runs = _record_runs(monkeypatch)

    retry.drain_retry_queue(db_session, now=pass_started)

    assert [run_id for run_id, _ in runs] == [str(rows[0].id), str(rows[1].id)]
    assert runs[1][1] == first_finished
    db_session.expire_all()
    second = db_session.get(AssetGraphExecution, rows[1].id)
    assert second.last_started_at.replace(tzinfo=timezone.utc) == first_finished


def test_a_row_another_drain_took_while_it_waited_is_not_run_twice(
    db_session: Session, rows: list[AssetGraphExecution], monkeypatch: pytest.MonkeyPatch
) -> None:
    second_id = rows[1].id

    def other_drain_claims_the_second_row(session: Session, run_count: int) -> None:
        if run_count == 1:
            taken = session.get(AssetGraphExecution, second_id)
            taken.status = AssetGraphExecutionStatus.RUNNING
            taken.attempts = 1
            session.add(taken)

    runs = _record_runs(monkeypatch, during_run=other_drain_claims_the_second_row)

    retry.drain_retry_queue(db_session, now=datetime.now(timezone.utc))

    assert [run_id for run_id, _ in runs] == [str(rows[0].id)]
    db_session.expire_all()
    second = db_session.get(AssetGraphExecution, second_id)
    assert second.status == AssetGraphExecutionStatus.RUNNING
    assert second.attempts == 1


def test_a_row_rescheduled_while_it_waited_runs_at_its_new_time(
    db_session: Session, rows: list[AssetGraphExecution], monkeypatch: pytest.MonkeyPatch
) -> None:
    second_id = rows[1].id
    later = datetime.now(timezone.utc) + timedelta(minutes=5)

    def a_write_pushes_the_second_row_back(session: Session, run_count: int) -> None:
        if run_count == 1:
            pushed = session.get(AssetGraphExecution, second_id)
            pushed.next_attempt_at = later
            session.add(pushed)

    runs = _record_runs(monkeypatch, during_run=a_write_pushes_the_second_row_back)

    retry.drain_retry_queue(db_session, now=datetime.now(timezone.utc))

    assert [run_id for run_id, _ in runs] == [str(rows[0].id)]
    db_session.expire_all()
    second = db_session.get(AssetGraphExecution, second_id)
    assert second.status == AssetGraphExecutionStatus.QUEUED
    assert second.attempts == 0
