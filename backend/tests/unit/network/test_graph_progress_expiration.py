"""Active graph work survives long builds; repeated heartbeats cannot extend it."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

from backend.modules.asset_graph.dispatch.progress import GraphProgress
from backend.modules.asset_graph.dispatch.status import is_stale_running_execution
from backend.modules.asset_graph.runtime import deadline as deadline_module
from backend.modules.asset_graph.runtime.deadline import (
    GRAPH_STATEMENT_TIMEOUT_MS,
    GraphExecutionDeadline,
    GraphExecutionDeadlineExceeded,
    graph_statement_timeout_ms,
)


class MemorySession:
    def __init__(self, row):
        self.row = row

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def get(self, *_args):
        return self.row

    def add(self, _row):
        return None

    def commit(self):
        return None


def test_completed_pages_extend_budget_but_repeated_reports_do_not(monkeypatch):
    tick = [0.0]
    monkeypatch.setattr(deadline_module.time, "monotonic", lambda: tick[0])
    deadline = GraphExecutionDeadline.from_now(1500, renew_on_progress=True)
    row = SimpleNamespace(cancel_requested_at=None, status="running")
    progress = GraphProgress(uuid4(), session_factory=lambda: MemorySession(row), deadline=deadline)
    progress.report("insert_edges", items=0, total=200000)
    for items in (50000, 100000, 150000):
        tick[0] += 1000
        progress.report("insert_edges", items=items, total=200000, force=True)
        assert deadline.expires_at == tick[0] + 1500
        assert graph_statement_timeout_ms(deadline) == GRAPH_STATEMENT_TIMEOUT_MS
    # The run is older than both the former 25-minute budget and 30-minute sweep.
    assert tick[0] > 1800
    last_progress = row.telemetry["last_progress_at"]
    tick[0] += 1000
    progress.report("insert_edges", items=150000, total=200000, force=True)
    assert deadline.expires_at == 4500
    assert row.telemetry["last_progress_at"] == last_progress
    tick[0] = 4501
    with pytest.raises(GraphExecutionDeadlineExceeded):
        progress.report("insert_edges", items=200000, total=200000, force=True)


def test_revisiting_a_stage_without_more_work_does_not_renew(monkeypatch):
    tick = [0.0]
    monkeypatch.setattr(deadline_module.time, "monotonic", lambda: tick[0])
    deadline = GraphExecutionDeadline.from_now(100, renew_on_progress=True)
    row = SimpleNamespace(cancel_requested_at=None, status="running")
    progress = GraphProgress(uuid4(), session_factory=lambda: MemorySession(row), deadline=deadline)
    progress.report("first", items=1)
    tick[0] = 10
    progress.report("second", items=1)
    assert deadline.expires_at == 110
    tick[0] = 20
    progress.report("first", items=1)
    assert deadline.expires_at == 110
    progress.report("first", items=1, bytes_written=512)
    assert deadline.expires_at == 120


def test_explicit_end_to_end_budget_is_not_extended(monkeypatch):
    tick = [0.0]
    monkeypatch.setattr(deadline_module.time, "monotonic", lambda: tick[0])
    deadline = GraphExecutionDeadline.from_now(100)
    tick[0] = 90
    deadline.record_progress()
    assert deadline.expires_at == 100


@pytest.mark.parametrize("age,expected_stale", [(1, False), (31, True)])
@pytest.mark.parametrize(
    "asset_key",
    [
        "network_graph_projection",
        "network_graph_projection_operational",
        "network_graph_projection_all",
    ],
)
def test_dispatch_uses_last_forward_progress_for_graph(age, expected_stale, asset_key):
    now = datetime.now(timezone.utc)
    row = SimpleNamespace(
        status="running",
        asset_key=asset_key,
        source="manual",
        last_started_at=now - timedelta(hours=2),
        telemetry={"last_progress_at": (now - timedelta(minutes=age)).isoformat()},
    )
    assert is_stale_running_execution(row, now=now) is expected_stale


@pytest.mark.parametrize("progress", [None, "bad", "future", "before_attempt"])
def test_invalid_progress_cannot_keep_old_execution_alive(progress):
    now = datetime.now(timezone.utc)
    if progress == "future":
        progress = (now + timedelta(hours=1)).isoformat()
    elif progress == "before_attempt":
        progress = (now - timedelta(hours=3)).isoformat()
    row = SimpleNamespace(
        status="running",
        asset_key="network_graph_projection",
        source="manual",
        last_started_at=now - timedelta(hours=2),
        telemetry={"last_progress_at": progress},
    )
    assert is_stale_running_execution(row, now=now)


def test_non_graph_execution_expiration_is_unchanged():
    now = datetime.now(timezone.utc)
    row = SimpleNamespace(
        status="running",
        asset_key="other_asset",
        source="manual",
        last_started_at=now - timedelta(hours=2),
        telemetry={"last_progress_at": now.isoformat()},
    )
    assert is_stale_running_execution(row, now=now)


@pytest.mark.parametrize("age,should_retry", [(2, False), (31, True)])
def test_retry_sweep_preserves_long_running_graph_with_forward_progress(
    db_session, age, should_retry
):
    from backend.models.assets.graph_executions import AssetGraphExecution
    from backend.modules.asset_graph.dispatch.status import has_due_retry_rows, next_retry_rows

    now = datetime.now(timezone.utc)
    row = AssetGraphExecution(
        asset_key="network_graph_projection",
        partition_key=str(uuid4()),
        dedupe_key=f"progress-retry-{uuid4()}",
        source="manual",
        status="running",
        last_started_at=now - timedelta(hours=2),
        telemetry={"last_progress_at": (now - timedelta(minutes=age)).isoformat()},
        next_attempt_at=now,
    )
    db_session.add(row)
    db_session.commit()
    assert has_due_retry_rows(db_session, now=now) is should_retry
    retries = next_retry_rows(db_session, now=now, limit=10)
    assert (row.id in {item.id for item in retries}) is should_retry
    db_session.refresh(row)
    assert row.status == ("queued" if should_retry else "running")
