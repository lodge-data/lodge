from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

import backend.modules.managed_pipelines.events.service as events
from backend.models.pipelines import ManagedPipelineRun, ManagedPipelineRunNode


class _SessionRecorder:
    def __init__(self) -> None:
        self.added: list[Any] = []

    def add(self, value: Any) -> None:
        self.added.append(value)


def test_emit_node_progress_appends_event_on_phase_change(
    monkeypatch,
) -> None:
    emitted: list[dict[str, Any]] = []
    monkeypatch.setattr(events, "emit_run_event", lambda *args, **kwargs: emitted.append(kwargs))
    run = _run()
    node = _node(run.id, counts={})

    events.emit_node_progress(
        _SessionRecorder(),
        run,
        node,
        phase="extract",
        phase_label="Extract",
        counts={"processed": 1},
        now=datetime.now(timezone.utc),
    )

    assert len(emitted) == 1
    assert emitted[0]["kind"] == "node.progress"
    assert node.counts["processed"] == 1


def test_emit_node_progress_updates_counts_without_repeated_event(
    monkeypatch,
) -> None:
    emitted: list[dict[str, Any]] = []
    monkeypatch.setattr(events, "emit_run_event", lambda *args, **kwargs: emitted.append(kwargs))
    run = _run()
    node = _node(run.id, counts={"phase": "extract", "phase_label": "Extract", "processed": 1})

    events.emit_node_progress(
        _SessionRecorder(),
        run,
        node,
        phase="extract",
        phase_label="Extract",
        counts={"processed": 2},
        now=datetime.now(timezone.utc),
    )

    assert emitted == []
    assert node.counts["processed"] == 2


def test_isolated_progress_engine_uses_configured_sync_driver(monkeypatch) -> None:
    created_urls: list[str] = []
    created_options: list[dict[str, Any]] = []

    def create_engine(url: str, **options: Any) -> object:
        created_urls.append(url)
        created_options.append(options)
        return object()

    monkeypatch.setattr(
        events.settings,
        "database_url",
        "postgresql+asyncpg://127.0.0.1:5432/lodge_test",
    )
    monkeypatch.setattr(
        events,
        "create_engine",
        create_engine,
    )
    monkeypatch.setattr(events.settings, "worker_progress_pool_size", 1)
    monkeypatch.setattr(events.settings, "worker_progress_max_overflow", 1)
    monkeypatch.setattr(events, "_progress_engine", None)

    try:
        events._get_progress_engine()
    finally:
        monkeypatch.setattr(events, "_progress_engine", None)

    assert created_urls == ["postgresql://127.0.0.1:5432/lodge_test"]
    assert created_options == [
        {
            "pool_size": 1,
            "max_overflow": 1,
            "pool_pre_ping": True,
            "pool_recycle": 1800,
            "connect_args": events.PG_KEEPALIVE_CONNECT_ARGS,
        }
    ]


def _run() -> ManagedPipelineRun:
    return ManagedPipelineRun(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        status="running",
    )


def _node(run_id: uuid.UUID, *, counts: dict[str, Any]) -> ManagedPipelineRunNode:
    return ManagedPipelineRunNode(
        id=uuid.uuid4(),
        run_id=run_id,
        definition_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        node_key="materialize",
        node_type="datatable_materialization",
        status="running",
        counts=counts,
    )
