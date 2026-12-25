"""Queued asset-graph work wakes the worker lane, and only once it is durable."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.network.projections import NETWORK_GRAPH_PROJECTION_ASSET_KEY
from backend.models.projects.projects import Project
from backend.modules.asset_graph.assets.network_graph_projection import (
    NETWORK_GRAPH_PROJECTION_PARTITION_SPEC,
)
from backend.modules.asset_graph.core.dynamic_partitions import add_partition_key
from backend.modules.asset_graph.dispatch.drain_after_commit import (
    remember_pending_retry_time,
    schedule_asset_graph_drain_after_commit,
    take_pending_retry_time,
)
from backend.modules.asset_graph.dispatch.pending import promote_pending_trigger
from backend.modules.asset_graph.dispatch.single import enqueue_asset_execution

pytestmark = [pytest.mark.usefixtures("async_redis")]


def test_savepoint_commit_waits_for_the_outer_durable_commit(db_session, monkeypatch):
    drains = _capture_drains(monkeypatch)
    schedule_asset_graph_drain_after_commit(db_session)
    with db_session.begin_nested():
        db_session.execute(text("SELECT 1"))
        schedule_asset_graph_drain_after_commit(db_session, delay_ms=60_000)
    assert drains == []
    db_session.commit()
    assert sorted(value.get("delay_ms", 0) for value in drains) == [0, 60_000]


def test_savepoint_rollback_preserves_outer_wakes_and_retry_deadlines(db_session, monkeypatch):
    drains = _capture_drains(monkeypatch)
    execution_id = uuid.uuid4()
    deadline = datetime.now(timezone.utc) + timedelta(minutes=1)
    schedule_asset_graph_drain_after_commit(db_session, delay_ms=60_000)
    remember_pending_retry_time(db_session, execution_id, deadline)
    outer = db_session.begin_nested()
    db_session.execute(text("SELECT 1"))
    schedule_asset_graph_drain_after_commit(db_session, delay_ms=30_000)
    with db_session.begin_nested():
        db_session.execute(text("SELECT 1"))
        schedule_asset_graph_drain_after_commit(db_session)
        remember_pending_retry_time(db_session, execution_id, deadline + timedelta(minutes=1))
    outer.rollback()
    assert drains == []
    assert take_pending_retry_time(db_session, execution_id) == deadline
    db_session.commit()
    assert drains == [{"delay_ms": 60_000}]


def test_compute_owned_commit_closes_savepoint_and_publishes_once(db_session, monkeypatch):
    drains = _capture_drains(monkeypatch)
    nested = db_session.begin_nested()
    db_session.execute(text("SELECT 1"))
    schedule_asset_graph_drain_after_commit(db_session, delay_ms=60_000)
    db_session.commit()
    assert not nested.is_active
    assert drains == [{"delay_ms": 60_000}]
    db_session.commit()
    assert drains == [{"delay_ms": 60_000}]


def test_immediate_and_delayed_wakes_are_both_retained_after_commit(db_session, monkeypatch):
    drains = _capture_drains(monkeypatch)
    for delay in (0, 30_000, 60_000, 60_000):
        schedule_asset_graph_drain_after_commit(db_session, delay_ms=delay)
    assert drains == []
    db_session.commit()
    assert sorted(value.get("delay_ms", 0) for value in drains) == [0, 30_000, 60_000]


def test_delayed_wake_is_discarded_on_rollback(db_session, project, monkeypatch):
    drains = _capture_drains(monkeypatch)
    db_session.get(Project, project.id)
    schedule_asset_graph_drain_after_commit(db_session, delay_ms=60_000)
    db_session.rollback()
    db_session.commit()
    assert drains == []


def test_failed_delayed_wake_does_not_suppress_other_committed_wakes(
    db_session, monkeypatch, caplog
):
    drains = []

    def send(**kwargs):
        if kwargs.get("delay_ms") == 30_000:
            raise RuntimeError("broker rejected one wake")
        drains.append(kwargs)

    monkeypatch.setattr("backend.workers.asset_graph.enqueue_asset_graph_drain", send)
    for delay in (0, 30_000, 60_000):
        schedule_asset_graph_drain_after_commit(db_session, delay_ms=delay)
    db_session.commit()
    assert sorted(value.get("delay_ms", 0) for value in drains) == [0, 60_000]
    assert "Failed to enqueue committed asset-graph work" in caplog.text


def test_negative_delay_is_rejected_before_commit(db_session, monkeypatch):
    drains = _capture_drains(monkeypatch)
    with pytest.raises(ValueError, match="negative"):
        schedule_asset_graph_drain_after_commit(db_session, delay_ms=-1)
    db_session.commit()
    assert drains == []


def _capture_drains(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, object]]:
    drains: list[dict[str, object]] = []
    monkeypatch.setattr(
        "backend.workers.asset_graph.enqueue_asset_graph_drain",
        lambda **kwargs: drains.append(kwargs),
    )
    return drains


def test_enqueue_sends_one_drain_after_commit(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The worker fleet scales from zero on broker messages, so a QUEUED row
    without one waited on the scheduler tick. One message per commit, however
    many rows the transaction queued."""
    drains = _capture_drains(monkeypatch)
    add_partition_key(db_session, NETWORK_GRAPH_PROJECTION_PARTITION_SPEC, str(project.id))
    enqueue_asset_execution(
        db_session,
        NETWORK_GRAPH_PROJECTION_ASSET_KEY,
        partition_key=str(project.id),
        source="test",
        tenant_id=project.tenant_id,
    )
    enqueue_asset_execution(
        db_session,
        NETWORK_GRAPH_PROJECTION_ASSET_KEY,
        partition_key=str(project.id),
        source="test",
        tenant_id=project.tenant_id,
    )
    assert drains == []

    db_session.commit()

    assert len(drains) == 1


def test_rolled_back_enqueue_sends_no_drain(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    drains = _capture_drains(monkeypatch)
    add_partition_key(db_session, NETWORK_GRAPH_PROJECTION_PARTITION_SPEC, str(project.id))
    db_session.commit()
    drains.clear()
    enqueue_asset_execution(
        db_session,
        NETWORK_GRAPH_PROJECTION_ASSET_KEY,
        partition_key=str(project.id),
        source="test",
        tenant_id=project.tenant_id,
    )

    db_session.rollback()
    db_session.commit()

    assert drains == []


@pytest.mark.parametrize("commit", [True, False])
def test_promoted_trigger_wakes_only_after_durable_closeout(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch, commit: bool
) -> None:
    drains = _capture_drains(monkeypatch)
    add_partition_key(db_session, NETWORK_GRAPH_PROJECTION_PARTITION_SPEC, str(project.id))
    row = enqueue_asset_execution(
        db_session,
        NETWORK_GRAPH_PROJECTION_ASSET_KEY,
        partition_key=str(project.id),
        source="test",
        tenant_id=project.tenant_id,
    )
    db_session.commit()
    drains.clear()
    now = datetime.now(timezone.utc)
    row.pending_trigger_event_at = now
    row.status = "succeeded"
    db_session.add(row)
    assert promote_pending_trigger(db_session, row=row, now=now)
    assert drains == []
    if commit:
        db_session.commit()
    else:
        db_session.rollback()
        db_session.commit()
    assert len(drains) == int(commit)


@pytest.mark.parametrize(
    ("status", "cancel_requested"),
    [("cancelled", False), ("succeeded", True), ("cancelled", True)],
)
def test_pending_trigger_cannot_revive_cancelled_work(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    status: str,
    cancel_requested: bool,
) -> None:
    drains = _capture_drains(monkeypatch)
    add_partition_key(db_session, NETWORK_GRAPH_PROJECTION_PARTITION_SPEC, str(project.id))
    row = enqueue_asset_execution(
        db_session,
        NETWORK_GRAPH_PROJECTION_ASSET_KEY,
        partition_key=str(project.id),
        source="test",
        tenant_id=project.tenant_id,
    )
    db_session.commit()
    drains.clear()
    now = datetime.now(timezone.utc)
    row.status = status
    row.pending_trigger_event_at = now
    row.cancel_requested_at = now if cancel_requested else None
    db_session.add(row)
    assert not promote_pending_trigger(db_session, row=row, now=now)
    db_session.commit()
    assert row.status == status
    assert drains == []
