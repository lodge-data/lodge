"""Prometheus projection of persisted detached property-index telemetry."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator, Mapping
from decimal import Decimal
from typing import Any

from prometheus_client.core import GaugeMetricFamily
from prometheus_client.registry import Collector
from sqlalchemy import text

logger = logging.getLogger(__name__)

_TERMINAL_RUN_LIMIT = 1_000

_QUERY = text(
    f"""
    SELECT child.id::text AS child_run,
           child.materialization_run_id::text AS parent_run,
           child.mapping_id::text AS mapping,
           mapping.name AS mapping_name,
           child.status,
           child.stage AS current_stage,
           child.rows_processed,
           child.rows_total,
           child.work_units_done,
           child.work_units_total,
           child.dispatch_count,
           child.attempt_count,
           extract(epoch FROM child.created_at) AS created_at,
           extract(epoch FROM child.first_claimed_at) AS first_claimed_at,
           extract(epoch FROM child.heartbeat_at) AS heartbeat_at,
           extract(epoch FROM child.progress_at) AS progress_at,
           extract(epoch FROM child.active_stage_started_at) AS active_stage_started_at,
           extract(epoch FROM child.active_stage_heartbeat_at) AS active_stage_heartbeat_at,
           extract(epoch FROM child.cancel_requested_at) AS cancel_requested_at,
           extract(epoch FROM child.completed_at) AS completed_at,
           child.telemetry
    FROM tabular_ontology_property_index_runs child
    JOIN tabular_ontology_mappings mapping ON mapping.id = child.mapping_id
    WHERE child.status IN ('queued', 'queued_v2', 'running', 'running_v2', 'stalled', 'stalled_v2')
       OR child.id IN (
           SELECT terminal.id
           FROM tabular_ontology_property_index_runs terminal
           WHERE terminal.status IN ('completed', 'failed', 'cancelled')
             AND terminal.completed_at >= now() - interval '24 hours'
           ORDER BY terminal.completed_at DESC, terminal.id DESC
           LIMIT {_TERMINAL_RUN_LIMIT}
       )
    """
)

_ROW_BATCH_SIZE = 128
_ALLOWED_STAGES = frozenset(
    {
        "load_entity_page",
        "load_run_state",
        "indexing_properties",
        "index_typed_property_values",
        "commit_page",
        "publish_stage_boundary",
        "publish_page_progress",
        "terminal_success_transition",
        "terminal_failure_transition",
        "terminal_cancel_transition",
    }
)

_RUN_LABELS = ["child_run", "parent_run", "mapping", "mapping_name", "status"]
_STAGE_LABELS = [*_RUN_LABELS, "stage"]


class PropertyIndexStageCollector(Collector):
    def collect(self) -> Iterator[GaugeMetricFamily]:
        stage_gauges = {
            name: GaugeMetricFamily(
                f"lodge_materialization_property_index_stage_{name}",
                help_text,
                labels=_STAGE_LABELS,
            )
            for name, help_text in (
                ("seconds", "Cumulative child stage wall-clock seconds."),
                ("cpu_seconds", "Cumulative child stage worker-thread CPU seconds."),
                ("calls", "Cumulative child stage calls."),
                ("failed_calls", "Cumulative failed child stage calls."),
                ("items", "Cumulative child stage entities."),
                ("pages", "Cumulative child stage pages."),
                ("attempted_items", "Cumulative child stage entities attempted."),
                ("attempted_pages", "Cumulative child stage pages attempted."),
                ("db_calls", "Cumulative SQL calls attributed to the child stage."),
                ("db_seconds", "Cumulative SQL execution seconds attributed to the child stage."),
            )
        }
        rss_gauge = GaugeMetricFamily(
            "lodge_materialization_property_index_stage_process_rss_megabytes",
            "Worker process RSS context sampled at child stage boundaries and during execution.",
            labels=[*_STAGE_LABELS, "kind"],
        )
        active_gauge = GaugeMetricFamily(
            "lodge_materialization_property_index_active",
            "Latest persisted in-flight measurement for the active child stage.",
            labels=[*_STAGE_LABELS, "kind"],
        )
        progress_gauge = GaugeMetricFamily(
            "lodge_materialization_property_index_rows",
            "Detached property-index child rows by progress kind.",
            labels=[*_RUN_LABELS, "current_stage", "kind"],
        )
        lifecycle_gauge = GaugeMetricFamily(
            "lodge_materialization_property_index_lifecycle_count",
            "Detached property-index child dispatch and attempt counts.",
            labels=[*_RUN_LABELS, "kind"],
        )
        timestamp_gauge = GaugeMetricFamily(
            "lodge_materialization_property_index_timestamp_seconds",
            "Detached property-index lifecycle timestamps as Unix seconds.",
            labels=[*_RUN_LABELS, "kind"],
        )
        status_gauge = GaugeMetricFamily(
            "lodge_materialization_property_index_status",
            "One for the child run's current lifecycle status.",
            labels=_RUN_LABELS,
        )
        publication_failures_gauge = GaugeMetricFamily(
            "lodge_materialization_property_index_publication_failures",
            "Transient in-flight telemetry publication failures retained on the child run.",
            labels=_RUN_LABELS,
        )
        gauges = (
            *stage_gauges.values(),
            rss_gauge,
            active_gauge,
            progress_gauge,
            lifecycle_gauge,
            timestamp_gauge,
            status_gauge,
            publication_failures_gauge,
        )
        try:
            from backend.app_database import engine

            with engine.connect() as connection:
                result = connection.execution_options(
                    stream_results=True, max_row_buffer=_ROW_BATCH_SIZE
                ).execute(_QUERY)
                for row in result.mappings().yield_per(_ROW_BATCH_SIZE):
                    _add_row_metrics(
                        row,
                        stage_gauges=stage_gauges,
                        rss_gauge=rss_gauge,
                        active_gauge=active_gauge,
                        progress_gauge=progress_gauge,
                        lifecycle_gauge=lifecycle_gauge,
                        timestamp_gauge=timestamp_gauge,
                        status_gauge=status_gauge,
                        publication_failures_gauge=publication_failures_gauge,
                    )
        except Exception:  # noqa: BLE001 - a telemetry scrape must remain available
            logger.debug("property-index telemetry query failed", exc_info=True)
            # A cursor can fail after yielding some rows. Never publish that
            # partial active set as if it were complete; the next scrape can
            # retry the stream without hiding runs behind a silent truncation.
            for gauge in gauges:
                gauge.samples.clear()
            yield from gauges
            return
        yield from gauges


def _add_row_metrics(
    row: Mapping[Any, Any],
    *,
    stage_gauges: Mapping[str, GaugeMetricFamily],
    rss_gauge: GaugeMetricFamily,
    active_gauge: GaugeMetricFamily,
    progress_gauge: GaugeMetricFamily,
    lifecycle_gauge: GaugeMetricFamily,
    timestamp_gauge: GaugeMetricFamily,
    status_gauge: GaugeMetricFamily,
    publication_failures_gauge: GaugeMetricFamily,
) -> None:
    labels = [str(row[name] or "") for name in _RUN_LABELS]
    current_stage = _safe_stage(row["current_stage"])
    status_gauge.add_metric(labels, 1)
    for kind, column in (
        ("processed", "rows_processed"),
        ("total", "rows_total"),
        ("work_done", "work_units_done"),
        ("work_total", "work_units_total"),
    ):
        progress_gauge.add_metric([*labels, current_stage, kind], _as_float(row[column]))
    lifecycle_gauge.add_metric([*labels, "dispatches"], _as_float(row["dispatch_count"]))
    lifecycle_gauge.add_metric([*labels, "attempts"], _as_float(row["attempt_count"]))
    for kind, column in _TIMESTAMP_COLUMNS:
        value = row[column]
        if value is not None:
            timestamp_gauge.add_metric([*labels, kind], _as_float(value))
    telemetry = _object(row["telemetry"])
    publication = _object(telemetry.get("publication"))
    publication_failures_gauge.add_metric(labels, _as_float(publication.get("failed_calls")))
    for name, gauge in stage_gauges.items():
        _add_stage_values(gauge, labels, telemetry.get(name))
    for kind in ("start", "end", "peak"):
        _add_stage_values(
            rss_gauge,
            labels,
            telemetry.get(f"process_rss_{kind}_mb"),
            suffix=[kind],
        )
    active = _object(telemetry.get("active"))
    active_stage = str(active.get("stage") or "")
    if active_stage in _ALLOWED_STAGES:
        for kind in ("seconds", "process_rss_mb"):
            value = active.get(kind)
            if isinstance(value, (int, float)):
                active_gauge.add_metric([*labels, active_stage, kind], float(value))


def _object(value: object) -> dict[str, object]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def _add_stage_values(
    gauge: GaugeMetricFamily,
    labels: list[str],
    values: object,
    *,
    suffix: list[str] | None = None,
) -> None:
    if not isinstance(values, dict):
        return
    for stage, value in values.items():
        if str(stage) not in _ALLOWED_STAGES:
            continue
        try:
            gauge.add_metric([*labels, str(stage), *(suffix or [])], float(value))
        except (TypeError, ValueError):
            continue


def _as_float(value: object) -> float:
    if not isinstance(value, (int, float, str, Decimal)):
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _safe_stage(value: object) -> str:
    stage = str(value or "")
    return stage if stage in _ALLOWED_STAGES else ""


_TIMESTAMP_COLUMNS = (
    ("created", "created_at"),
    ("claimed", "first_claimed_at"),
    ("heartbeat", "heartbeat_at"),
    ("progress", "progress_at"),
    ("active_stage_started", "active_stage_started_at"),
    ("active_stage_heartbeat", "active_stage_heartbeat_at"),
    ("cancel_requested", "cancel_requested_at"),
    ("completed", "completed_at"),
)


__all__ = ["PropertyIndexStageCollector"]
