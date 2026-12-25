"""Live graph projection telemetry contracts."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from prometheus_client.core import GaugeMetricFamily

from backend.core.observability.network_projection_collector import _add_row_metrics
from backend.modules.asset_graph.assets.network_graph_projection import (
    _graph_progress_reporter,
    _set_graph_application_name,
)
from backend.modules.asset_graph.dispatch import progress as graph_progress
from backend.modules.asset_graph.dispatch.progress import GraphProgress, GraphProgressCancelled

pytestmark = pytest.mark.unit


def test_active_graph_stage_exports_items_bytes_db_wait_and_rss() -> None:
    labels = ["execution", "project", "branch", "running"]
    now_epoch = datetime.now(timezone.utc).timestamp()
    row = {
        "execution": "run-1",
        "project": "project-1",
        "branch": "main",
        "status": "running",
        "attempts": 1,
        "max_attempts": 3,
        "error_count": 0,
        "created_at": None,
        "next_attempt_at": None,
        "trigger_at": None,
        "started_at": None,
        "finished_at": None,
        "dead_lettered_at": None,
        "current_stage": "binary_edge_read",
        "rows_processed": 4096,
        "rows_total": 10000,
        "active_stage_started_at": now_epoch - 12.0,
        "active_stage_heartbeat_at": now_epoch - 1.0,
        "telemetry": {
            "rss_current_bytes": 123,
            "current_sql": "network_graph_projection_edges",
            "stages": {
                "binary_edge_read": {
                    "seconds": 11.5,
                    "bytes": 9876,
                    "db_wait_seconds": 8.25,
                    "rss_peak_bytes": 456,
                }
            },
        },
        "node_count": None,
        "edge_count": None,
        "stage_seconds": None,
        "layout_seconds": None,
        "layout_nodes": None,
    }
    gauges = [
        GaugeMetricFamily("status", "", labels=["execution", "project", "branch", "status"]),
        GaugeMetricFamily("lifecycle", "", labels=[*labels, "kind"]),
        GaugeMetricFamily("timestamps", "", labels=[*labels, "kind"]),
        GaugeMetricFamily("outputs", "", labels=[*labels, "kind"]),
        GaugeMetricFamily("stages", "", labels=[*labels, "stage"]),
        GaugeMetricFamily("active", "", labels=[*labels, "stage"]),
        GaugeMetricFamily("items", "", labels=[*labels, "stage"]),
        GaugeMetricFamily("bytes", "", labels=[*labels, "stage"]),
        GaugeMetricFamily("db", "", labels=[*labels, "stage"]),
        GaugeMetricFamily("rss", "", labels=[*labels, "stage"]),
        GaugeMetricFamily("sql", "", labels=[*labels, "stage", "sql"]),
    ]
    _add_row_metrics(
        row,
        status_gauge=gauges[0],
        lifecycle_gauge=gauges[1],
        timestamp_gauge=gauges[2],
        output_gauge=gauges[3],
        stage_gauge=gauges[4],
        active_stage_gauge=gauges[5],
        active_items_gauge=gauges[6],
        active_bytes_gauge=gauges[7],
        active_db_seconds_gauge=gauges[8],
        active_rss_gauge=gauges[9],
        active_sql_gauge=gauges[10],
    )
    assert gauges[6].samples[0].value == 4096
    assert gauges[7].samples[0].value == 9876
    assert gauges[8].samples[0].value == 8.25
    assert gauges[9].samples[0].value == 456
    assert gauges[10].samples[0].labels["sql"] == "network_graph_projection_edges"
    assert gauges[5].samples[0].value >= 11.5


def test_graph_progress_checks_cancellation_at_a_stage_checkpoint() -> None:
    execution_id = uuid4()
    row = SimpleNamespace(cancel_requested_at=datetime.now(timezone.utc), status="cancelled")

    class Session:
        def __enter__(self) -> "Session":
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def get(self, _model: object, requested_id: object) -> object:
            assert requested_id == execution_id
            return row

    with pytest.raises(GraphProgressCancelled):
        GraphProgress(execution_id, session_factory=lambda: Session()).report(
            "binary_node_read",
            items=4096,
            total=10000,
            force=True,
        )


def test_graph_progress_accumulates_noncontiguous_stage_segments() -> None:
    execution_id = uuid4()
    row = SimpleNamespace(cancel_requested_at=None, status="running")

    class Session:
        def __enter__(self) -> "Session":
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def get(self, _model: object, _requested_id: object) -> object:
            return row

        def add(self, _row: object) -> None:
            return None

        def commit(self) -> None:
            return None

    progress = GraphProgress(execution_id, session_factory=lambda: Session())
    progress.report("layout", items=0, total=1, force=True)
    progress._stage_started = datetime.now(timezone.utc) - timedelta(seconds=2)
    progress.report("binary_node_read", items=0, total=1, force=True)
    progress._stage_started = datetime.now(timezone.utc) - timedelta(seconds=3)
    progress.report("layout", items=1, total=1, force=True)
    progress._stage_started = datetime.now(timezone.utc) - timedelta(seconds=1)
    progress.report("projection_rows", items=1, total=1, force=True)

    assert progress._stages["layout"]["seconds"] >= 3.0


def test_terminal_graph_stage_telemetry_is_exported() -> None:
    labels = ["execution", "project", "branch", "succeeded"]
    row = {
        "execution": "run-2",
        "project": "project-2",
        "branch": "main",
        "status": "succeeded",
        "attempts": 1,
        "max_attempts": 3,
        "error_count": 0,
        "created_at": None,
        "next_attempt_at": None,
        "trigger_at": None,
        "started_at": None,
        "finished_at": None,
        "dead_lettered_at": None,
        "current_stage": None,
        "rows_processed": 0,
        "rows_total": 0,
        "active_stage_started_at": None,
        "telemetry": {
            "stages": {
                "binary_pack_write": {
                    "seconds": 4.5,
                    "items": 100,
                    "bytes": 200,
                    "db_wait_seconds": 0.25,
                    "rss_peak_bytes": 300,
                }
            }
        },
        "node_count": 1,
        "edge_count": 1,
        "stage_seconds": None,
        "layout_seconds": None,
        "layout_nodes": None,
    }
    gauges = {
        suffix: GaugeMetricFamily(
            f"terminal_{suffix}", "", labels=[*labels, "stage"]
        )
        for suffix in ("seconds", "items", "bytes", "db_wait_seconds", "rss_bytes")
    }
    base = [GaugeMetricFamily("base", "", labels=[*labels, "kind"]) for _ in range(3)]
    _add_row_metrics(
        row,
        status_gauge=GaugeMetricFamily("status", "", labels=[*labels]),
        lifecycle_gauge=base[0],
        timestamp_gauge=base[1],
        output_gauge=base[2],
        stage_gauge=GaugeMetricFamily("stage", "", labels=[*labels, "stage"]),
        active_stage_gauge=GaugeMetricFamily("active", "", labels=[*labels, "stage"]),
        active_items_gauge=GaugeMetricFamily("items", "", labels=[*labels, "stage"]),
        active_bytes_gauge=GaugeMetricFamily("bytes", "", labels=[*labels, "stage"]),
        active_db_seconds_gauge=GaugeMetricFamily("db", "", labels=[*labels, "stage"]),
        active_rss_gauge=GaugeMetricFamily("rss", "", labels=[*labels, "stage"]),
        active_sql_gauge=GaugeMetricFamily("sql", "", labels=[*labels, "stage", "sql"]),
        terminal_stage_gauges=gauges,
    )
    assert gauges["seconds"].samples[0].value == 4.5
    assert gauges["items"].samples[0].value == 100
    assert gauges["bytes"].samples[0].value == 200
    assert gauges["db_wait_seconds"].samples[0].value == 0.25
    assert gauges["rss_bytes"].samples[0].value == 300


def test_graph_application_name_is_parameterized_and_uuid_preserved() -> None:
    execution_id = uuid4()
    calls: list[tuple[object, object]] = []

    class Session:
        def execute(self, statement: object, params: object) -> None:
            calls.append((statement, params))

    _set_graph_application_name(
        Session(),
        execution_id=execution_id,
        stage="projection_table_maintenance",
    )
    assert "set_config('application_name', :name, true)" in str(calls[0][0])
    assert str(execution_id) in calls[0][1]["name"]


def test_process_rss_uses_platform_units(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        graph_progress.resource,
        "getrusage",
        lambda _kind: SimpleNamespace(ru_maxrss=2048),
    )
    monkeypatch.setattr(graph_progress.sys, "platform", "linux")
    assert graph_progress.process_rss_bytes() == 2_097_152
    monkeypatch.setattr(graph_progress.sys, "platform", "darwin")
    assert graph_progress.process_rss_bytes() == 2048


def test_graph_application_name_is_set_once_per_stage() -> None:
    calls: list[tuple[object, object]] = []

    class Session:
        def execute(self, statement: object, params: object) -> None:
            calls.append((statement, params))

    class Progress:
        def report(self, _stage: str, **_values: object) -> None:
            return None

    report = _graph_progress_reporter(Session(), execution_id=uuid4(), progress=Progress())
    report("layout")
    report("layout")
    report("binary_edge_read")
    report("binary_edge_read", force=True)
    assert len(calls) == 3
