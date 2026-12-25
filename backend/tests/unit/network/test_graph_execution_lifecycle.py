"""Focused contracts for graph execution deadlines and trigger coalescing."""

from __future__ import annotations

import io
import time
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from backend.core.network.projections.binary.cache_metadata import (
    _DeadlineReader,
    put_blob_with_rollback_cleanup,
)
from backend.models.assets.graph_executions import AssetGraphExecution, AssetGraphExecutionStatus
from backend.modules.asset_graph.dispatch.pending import remember_pending_trigger
from backend.modules.asset_graph.dispatch.progress import GraphProgress
from backend.modules.asset_graph.runtime import deadline as deadline_module
from backend.modules.asset_graph.runtime.deadline import (
    GRAPH_STATEMENT_TIMEOUT_MS,
    GraphExecutionDeadline,
    GraphExecutionDeadlineExceeded,
)
from backend.modules.object_storage.azure import _upload_graph_stream

pytestmark = pytest.mark.unit


def test_graph_deadline_is_monotonic_and_expires() -> None:
    deadline = GraphExecutionDeadline.from_now(seconds=0.001)
    assert deadline.remaining_ms() >= 1
    time.sleep(0.01)
    with pytest.raises(GraphExecutionDeadlineExceeded):
        deadline.check()


def test_pending_trigger_keeps_latest_event_time() -> None:
    now = datetime.now(timezone.utc)
    row = AssetGraphExecution(
        id=uuid4(),
        asset_key="network_graph_projection",
        partition_key="project-1",
        dedupe_key="legacy\x1fmain\x1fnetwork_graph_projection\x1fproject-1",
        status=AssetGraphExecutionStatus.RUNNING,
        next_attempt_at=now + timedelta(minutes=5),
    )
    remember_pending_trigger(row, now)
    remember_pending_trigger(row, now - timedelta(seconds=1))
    assert row.pending_trigger_event_at == now


def test_graph_progress_keeps_execute_and_fetch_waits() -> None:
    progress = GraphProgress(uuid4(), session_factory=lambda: None)
    progress.record_sql(
        "projection_rows",
        "insert_nodes",
        execute_db_wait_seconds=1.25,
    )
    progress.record_sql(
        "projection_rows",
        "insert_nodes",
        fetch_db_wait_seconds=0.75,
    )
    assert progress._statements == [
        {
            "stage": "projection_rows",
            "sql": "insert_nodes",
            "execute_db_wait_seconds": 1.25,
            "fetch_db_wait_seconds": 0.75,
            "items": 0,
            "bytes": 0,
            "heartbeat_at": progress._statements[0]["heartbeat_at"],
        }
    ]


def test_artifact_upload_reader_stops_after_deadline() -> None:
    deadline = GraphExecutionDeadline.from_now(seconds=0.001)
    time.sleep(0.01)
    with pytest.raises(GraphExecutionDeadlineExceeded):
        _DeadlineReader(io.BytesIO(b"artifact"), deadline).read()


def test_azure_graph_upload_stops_before_next_block_after_deadline() -> None:
    class Blob:
        def __init__(self) -> None:
            self.blocks: list[dict[str, object]] = []
            self.committed = False

        def stage_block(self, **kwargs: object) -> None:
            self.blocks.append(kwargs)
            time.sleep(max(0.0, deadline.expires_at - time.monotonic()) + 0.001)

        def commit_block_list(self, *_args: object, **_kwargs: object) -> None:
            self.committed = True

    deadline = GraphExecutionDeadline.from_now(seconds=1.0)
    blob = Blob()
    token = deadline_module._ACTIVE_DEADLINE.set(deadline)
    try:
        with pytest.raises(GraphExecutionDeadlineExceeded):
            _upload_graph_stream(
                blob,
                io.BytesIO(b"a" * (8 * 1024 * 1024)),
                content_type="application/octet-stream",
            )
    finally:
        deadline_module._ACTIVE_DEADLINE.reset(token)
    assert len(blob.blocks) == 1
    assert blob.committed is False


def test_azure_graph_upload_recomputes_timeout_for_every_provider_call() -> None:
    class Deadline:
        def __init__(self) -> None:
            self.remaining = iter((9.8, 7.2, 4.6))

        def check(self) -> None:
            return None

        def remaining_seconds(self) -> float:
            return next(self.remaining)

    class Blob:
        def __init__(self) -> None:
            self.timeouts: list[int] = []

        def stage_block(self, **kwargs: object) -> None:
            self.timeouts.append(int(kwargs["read_timeout"]))

        def commit_block_list(self, *_args: object, **kwargs: object) -> None:
            self.timeouts.append(int(kwargs["read_timeout"]))

    deadline = Deadline()
    blob = Blob()
    token = deadline_module._ACTIVE_DEADLINE.set(deadline)  # type: ignore[arg-type]
    try:
        _upload_graph_stream(
            blob,
            io.BytesIO(b"a" * (8 * 1024 * 1024)),
            content_type="application/octet-stream",
        )
    finally:
        deadline_module._ACTIVE_DEADLINE.reset(token)
    assert blob.timeouts == [9, 7, 4]


def test_new_artifact_is_deleted_when_deadline_expires_after_upload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Deadline:
        def __init__(self) -> None:
            self.checks = 0

        def check(self) -> None:
            self.checks += 1
            if self.checks >= 3:
                raise GraphExecutionDeadlineExceeded("expired")

    class Storage:
        def __init__(self, existed: bool) -> None:
            self.existed = existed
            self.put_keys: list[str] = []
            self.deleted_keys: list[str] = []

        def exists(self, _key: str) -> bool:
            return self.existed

        def put(self, key: str, _data: object, **_kwargs: object) -> None:
            self.put_keys.append(key)

        def delete(self, key: str) -> None:
            self.deleted_keys.append(key)

    class Session:
        def __init__(self) -> None:
            self.info: dict[str, object] = {}

    monkeypatch.setattr(
        "backend.core.network.projections.binary.cache_metadata._install_blob_rollback_hooks",
        lambda _session: None,
    )
    storage = Storage(existed=False)
    with pytest.raises(GraphExecutionDeadlineExceeded):
        put_blob_with_rollback_cleanup(
            Session(),
            storage,
            "graph.bin",
            b"payload",
            content_type="application/octet-stream",
            deadline=Deadline(),  # type: ignore[arg-type]
        )
    assert storage.put_keys == ["graph.bin"]
    assert storage.deleted_keys == ["graph.bin"]

    existing_storage = Storage(existed=True)
    with pytest.raises(GraphExecutionDeadlineExceeded):
        put_blob_with_rollback_cleanup(
            Session(),
            existing_storage,
            "graph.bin",
            b"payload",
            content_type="application/octet-stream",
            deadline=Deadline(),  # type: ignore[arg-type]
        )
    assert existing_storage.deleted_keys == []


def test_statement_timeout_is_the_minimum_of_remaining_budget_and_the_cap() -> None:
    """One statement may never be handed the whole run budget.

    Before this, the per-statement cap set at transaction start was overwritten
    by the deadline hook on every subsequent statement, so a single pathological
    plan could burn all 25 minutes and report only "deadline exceeded".
    """

    assert deadline_module.graph_statement_timeout_ms(None) == GRAPH_STATEMENT_TIMEOUT_MS
    generous = GraphExecutionDeadline.from_now(seconds=3600)
    assert deadline_module.graph_statement_timeout_ms(generous) == GRAPH_STATEMENT_TIMEOUT_MS
    nearly_done = GraphExecutionDeadline.from_now(seconds=5)
    remaining = deadline_module.graph_statement_timeout_ms(nearly_done)
    assert 0 < remaining <= 5_000


def test_graph_sql_stage_publishes_the_stage_before_its_first_statement() -> None:
    """A stage whose work is one long statement must still announce itself."""

    published: list[tuple[str, dict[str, object]]] = []

    class _Progress:
        def report(self, stage: str, **values: object) -> None:
            published.append((stage, values))

        def record_sql(self, *_args: object, **_kwargs: object) -> None:
            return None

        def check_cancelled(self) -> None:
            return None

    token = deadline_module._ACTIVE_PROGRESS.set(_Progress())
    try:
        with deadline_module.graph_sql_stage("layout_write_positions"):
            assert published == [
                ("layout_write_positions", {"current_sql": "layout_write_positions"})
            ]
    finally:
        deadline_module._ACTIVE_PROGRESS.reset(token)
