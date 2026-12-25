"""Expose per-run materialization telemetry from the database on ``/metrics``.

Container Apps workers have no Prometheus ingress, so every batch persists its
cumulative telemetry on the run row. This collector republishes those values
from the scraped API. One bounded query covers active runs and the 50 most
recent terminal runs; terminal samples are necessary to inspect final cleanup
and completion work that used to disappear at the first post-completion scrape.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator, Mapping
from typing import Any

from prometheus_client.core import GaugeMetricFamily
from prometheus_client.registry import Collector
from sqlalchemy import text

from backend.core.observability.materialization_iteration_metrics import (
    add_iteration_values,
    iteration_gauges,
)
from backend.core.observability.materialization_stage_contract import (
    AGGREGATE_SELECTION_MEASUREMENTS,
    AGGREGATE_SELECTIONS,
)
from backend.core.observability.materialization_stage_contract import (
    ALLOWED_STAGES as _ALLOWED_STAGES,
)
from backend.core.observability.materialization_stage_contract import (
    RUNTIME_PLAN_MEASUREMENTS as _RUNTIME_PLAN_MEASUREMENTS,
)
from backend.core.observability.materialization_stage_contract import (
    SOURCE_MEASUREMENTS as _SOURCE_MEASUREMENTS,
)
from backend.core.observability.metrics_export import DATABASE_REGISTRY

logger = logging.getLogger(__name__)

_TERMINAL_RUN_LIMIT = 50
_ROW_BATCH_SIZE = 128
_QUERY = text(
    f"""
    WITH recent_terminal AS (
        SELECT id
        FROM tabular_ontology_materialization_runs
        WHERE status IN ('completed', 'completed_with_errors', 'failed', 'cancelled')
          AND completed_at >= now() - interval '24 hours'
        ORDER BY completed_at DESC, id DESC
        LIMIT {_TERMINAL_RUN_LIMIT}
    )
    SELECT r.id::text AS run,
           r.mapping_id::text AS mapping,
           m.name AS mapping_name,
           r.status,
           CASE coalesce(r.execution_options->>'trigger_kind', 'manual')
             WHEN 'manual' THEN 'manual'
             WHEN 'event' THEN 'event'
             WHEN 'pipeline' THEN 'pipeline'
             WHEN 'scheduled' THEN 'scheduled'
             ELSE 'other'
           END AS trigger_kind,
           coalesce(r.stage, '') AS current_stage,
           r.rows_processed,
           r.rows_total,
           r.work_units_done,
           r.work_units_total,
           r.dispatch_count,
           r.attempt_count,
           r.failed_row_count,
           jsonb_array_length(coalesce(r.failures, '[]'::jsonb)) AS failure_sample_count,
           CASE WHEN r.error IS NULL THEN 0 ELSE 1 END AS terminal_error_count,
           extract(epoch FROM r.created_at) AS created_at,
           extract(epoch FROM r.started_at) AS started_at,
           extract(epoch FROM r.last_dispatched_at) AS last_dispatched_at,
           extract(epoch FROM r.first_claimed_at) AS first_claimed_at,
           extract(epoch FROM r.heartbeat_at) AS heartbeat_at,
           extract(epoch FROM r.progress_at) AS progress_at,
           extract(epoch FROM r.lease_expires_at) AS lease_expires_at,
           extract(epoch FROM r.dispatch_expires_at) AS dispatch_expires_at,
           extract(epoch FROM r.deadline_at) AS deadline_at,
           extract(epoch FROM r.updated_at) AS updated_at,
           extract(epoch FROM r.completed_at) AS completed_at,
           extract(epoch FROM r.active_stage_started_at) AS active_stage_started_at,
           extract(epoch FROM r.active_stage_heartbeat_at) AS active_stage_heartbeat_at,
           r.execution_options->'stage_timings'->'seconds' AS seconds,
           r.execution_options->'stage_timings'->'cpu_seconds' AS cpu_seconds,
           r.execution_options->'stage_timings'->'calls' AS calls,
           r.execution_options->'stage_timings'->'thread_cpu_seconds' AS thread_cpu_seconds,
           r.execution_options->'stage_timings'->'items' AS items,
           r.execution_options->'stage_timings'->'iteration_seconds' AS iteration_seconds,
           r.execution_options->'stage_timings'->'iteration_items' AS iteration_items,
           r.execution_options->'stage_timings'->'rss_start_mb' AS rss_start_mb,
           r.execution_options->'stage_timings'->'rss_end_mb' AS rss_end_mb,
           r.execution_options->'stage_timings'->'rss_peak_mb' AS rss_peak_mb,
           r.execution_options->'stage_timings'->'db_calls' AS db_calls,
           r.execution_options->'stage_timings'->'db_seconds' AS db_seconds,
           r.execution_options->'stage_timings'->'iteration_db_seconds'
             AS iteration_db_seconds,
           r.execution_options->'stage_timings'->'source' AS source,
           r.execution_options->'runtime_plan' AS runtime_plan
    FROM tabular_ontology_materialization_runs r
    JOIN tabular_ontology_mappings m ON m.id = r.mapping_id
    WHERE (r.status IN ('queued', 'running', 'claimed', 'stalled')
           OR r.id IN (SELECT id FROM recent_terminal))
    """
)
_SCRATCH_QUERY = text(
    "SELECT table_kind, reaper_calls, rows_reclaimed, wall_seconds, cpu_seconds, "
    "errors, rows_written, backlog_estimate "
    "FROM tabular_materialization_scratch_telemetry"
)

_RUN_LABELS = ["run", "mapping", "mapping_name", "trigger_kind"]
_STATUS_RUN_LABELS = [*_RUN_LABELS, "status"]
_STAGE_LABELS = [*_RUN_LABELS, "stage"]


class MaterializationStageCollector(Collector):
    def collect(self) -> Iterator[GaugeMetricFamily]:
        seconds_gauge = GaugeMetricFamily(
            "lodge_materialization_run_stage_seconds",
            "Cumulative wall-clock seconds per materialization run stage.",
            labels=_STAGE_LABELS,
        )
        cpu_gauge = GaugeMetricFamily(
            "lodge_materialization_run_stage_cpu_seconds",
            "Cumulative process CPU seconds per materialization run stage.",
            labels=_STAGE_LABELS,
        )
        thread_cpu_gauge = GaugeMetricFamily(
            "lodge_materialization_run_stage_thread_cpu_seconds",
            "Cumulative current-thread CPU seconds per materialization run stage.",
            labels=_STAGE_LABELS,
        )
        calls_gauge = GaugeMetricFamily(
            "lodge_materialization_run_stage_calls",
            "Cumulative calls per materialization run stage.",
            labels=_STAGE_LABELS,
        )
        items_gauge = GaugeMetricFamily(
            "lodge_materialization_run_stage_items",
            "Cumulative logical items handled per materialization run stage.",
            labels=_STAGE_LABELS,
        )
        (
            iteration_seconds_gauge,
            iteration_db_seconds_gauge,
            iteration_items_gauge,
        ) = iteration_gauges(_STAGE_LABELS)
        rss_gauge = GaugeMetricFamily(
            "lodge_materialization_run_stage_rss_megabytes",
            "Process RSS sampled at materialization stage boundaries by kind.",
            labels=[*_STAGE_LABELS, "kind"],
        )
        db_calls_gauge = GaugeMetricFamily(
            "lodge_materialization_run_stage_db_calls",
            "Database calls attributed to each materialization run stage.",
            labels=_STAGE_LABELS,
        )
        db_seconds_gauge = GaugeMetricFamily(
            "lodge_materialization_run_stage_db_seconds",
            "Database execution seconds attributed to each materialization run stage.",
            labels=_STAGE_LABELS,
        )
        source_gauge = GaugeMetricFamily(
            "lodge_materialization_run_source",
            "Bounded source acquisition counters and durations per materialization run.",
            labels=[*_RUN_LABELS, "measurement"],
        )
        runtime_plan_gauge = GaugeMetricFamily(
            "lodge_materialization_run_runtime_plan",
            "Selected fixed-cardinality worker pool and write-concurrency plan.",
            labels=[*_RUN_LABELS, "measurement"],
        )
        rows_processed_gauge = GaugeMetricFamily(
            "lodge_materialization_run_rows_processed",
            "Rows processed in the materialization run's current stage.",
            labels=[*_RUN_LABELS, "current_stage"],
        )
        rows_total_gauge = GaugeMetricFamily(
            "lodge_materialization_run_rows_total",
            "Total rows in the materialization run's current stage.",
            labels=[*_RUN_LABELS, "current_stage"],
        )
        work_units_gauge = GaugeMetricFamily(
            "lodge_materialization_run_work_units",
            "Monotonic materialization run work units by kind.",
            labels=[*_RUN_LABELS, "kind"],
        )
        lifecycle_count_gauge = GaugeMetricFamily(
            "lodge_materialization_run_lifecycle_count",
            "Materialization broker dispatch and worker attempt counts.",
            labels=[*_RUN_LABELS, "kind"],
        )
        status_gauge = GaugeMetricFamily(
            "lodge_materialization_run_status",
            "One for the materialization run's current lifecycle status.",
            labels=_STATUS_RUN_LABELS,
        )
        failure_gauge = GaugeMetricFamily(
            "lodge_materialization_run_failures",
            "Bounded materialization failure counts by fixed failure kind.",
            labels=[*_RUN_LABELS, "kind"],
        )
        timestamps_gauge = GaugeMetricFamily(
            "lodge_materialization_run_timestamp_seconds",
            "Materialization lifecycle timestamps as Unix seconds.",
            labels=[*_STATUS_RUN_LABELS, "kind"],
        )
        scratch_gauge = GaugeMetricFamily(
            "lodge_materialization_scratch",
            "DB-backed scratch write/reclamation/backlog telemetry by fixed table kind.",
            labels=["table_kind", "measurement"],
        )
        gauges = (
            seconds_gauge,
            cpu_gauge,
            thread_cpu_gauge,
            calls_gauge,
            items_gauge,
            iteration_seconds_gauge,
            iteration_db_seconds_gauge,
            iteration_items_gauge,
            rss_gauge,
            db_calls_gauge,
            db_seconds_gauge,
            source_gauge,
            runtime_plan_gauge,
            rows_processed_gauge,
            rows_total_gauge,
            work_units_gauge,
            lifecycle_count_gauge,
            status_gauge,
            failure_gauge,
            timestamps_gauge,
            scratch_gauge,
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
                        seconds_gauge=seconds_gauge,
                        cpu_gauge=cpu_gauge,
                        thread_cpu_gauge=thread_cpu_gauge,
                        calls_gauge=calls_gauge,
                        items_gauge=items_gauge,
                        iteration_seconds_gauge=iteration_seconds_gauge,
                        iteration_db_seconds_gauge=iteration_db_seconds_gauge,
                        iteration_items_gauge=iteration_items_gauge,
                        rss_gauge=rss_gauge,
                        db_calls_gauge=db_calls_gauge,
                        db_seconds_gauge=db_seconds_gauge,
                        source_gauge=source_gauge,
                        runtime_plan_gauge=runtime_plan_gauge,
                        rows_processed_gauge=rows_processed_gauge,
                        rows_total_gauge=rows_total_gauge,
                        work_units_gauge=work_units_gauge,
                        lifecycle_count_gauge=lifecycle_count_gauge,
                        status_gauge=status_gauge,
                        failure_gauge=failure_gauge,
                        timestamps_gauge=timestamps_gauge,
                    )
        except Exception:  # noqa: BLE001 - a scrape must never fail on telemetry
            logger.debug("materialization run telemetry query failed", exc_info=True)
            for gauge in gauges:
                gauge.samples.clear()
            yield from gauges
            return
        try:
            with engine.connect() as connection:
                scratch_rows = connection.execute(_SCRATCH_QUERY).mappings().all()
        except Exception:  # noqa: BLE001 - migration-safe during a rolling deploy
            logger.debug("materialization scratch telemetry query failed", exc_info=True)
            scratch_rows = []
        for row in scratch_rows:
            for measurement in (
                "reaper_calls",
                "rows_reclaimed",
                "wall_seconds",
                "cpu_seconds",
                "errors",
                "rows_written",
                "backlog_estimate",
            ):
                scratch_gauge.add_metric(
                    [str(row["table_kind"]), measurement], float(row[measurement] or 0)
                )
        yield from gauges


def _add_stage_values(
    gauge: GaugeMetricFamily,
    run_labels: list[str],
    values: object,
    suffix: list[str] | None = None,
) -> None:
    if isinstance(values, str):
        try:
            values = json.loads(values)
        except ValueError:
            return
    if not isinstance(values, dict):
        return
    for stage, value in values.items():
        if not _is_allowed_stage(str(stage)):
            continue
        try:
            gauge.add_metric([*run_labels, str(stage), *(suffix or [])], float(value))
        except (TypeError, ValueError):
            continue


def _add_row_metrics(
    row: Mapping[Any, Any],
    *,
    seconds_gauge: GaugeMetricFamily,
    cpu_gauge: GaugeMetricFamily,
    thread_cpu_gauge: GaugeMetricFamily,
    calls_gauge: GaugeMetricFamily,
    items_gauge: GaugeMetricFamily,
    iteration_seconds_gauge: GaugeMetricFamily,
    iteration_db_seconds_gauge: GaugeMetricFamily,
    iteration_items_gauge: GaugeMetricFamily,
    rss_gauge: GaugeMetricFamily,
    db_calls_gauge: GaugeMetricFamily,
    db_seconds_gauge: GaugeMetricFamily,
    source_gauge: GaugeMetricFamily,
    runtime_plan_gauge: GaugeMetricFamily,
    rows_processed_gauge: GaugeMetricFamily,
    rows_total_gauge: GaugeMetricFamily,
    work_units_gauge: GaugeMetricFamily,
    lifecycle_count_gauge: GaugeMetricFamily,
    status_gauge: GaugeMetricFamily,
    failure_gauge: GaugeMetricFamily,
    timestamps_gauge: GaugeMetricFamily,
) -> None:
    run_labels = [
        str(row["run"]),
        str(row["mapping"]),
        str(row["mapping_name"] or ""),
        str(row["trigger_kind"]),
    ]
    status_run_labels = [*run_labels, str(row["status"])]
    current_stage = _safe_stage(row["current_stage"])
    rows_processed_gauge.add_metric([*run_labels, current_stage], float(row["rows_processed"] or 0))
    rows_total_gauge.add_metric([*run_labels, current_stage], float(row["rows_total"] or 0))
    work_units_gauge.add_metric([*run_labels, "done"], float(row["work_units_done"] or 0))
    work_units_gauge.add_metric([*run_labels, "total"], float(row["work_units_total"] or 0))
    lifecycle_count_gauge.add_metric([*run_labels, "dispatches"], float(row["dispatch_count"] or 0))
    lifecycle_count_gauge.add_metric([*run_labels, "attempts"], float(row["attempt_count"] or 0))
    status_gauge.add_metric(status_run_labels, 1)
    for kind, column in (
        ("row_errors", "failed_row_count"),
        ("failure_samples", "failure_sample_count"),
        ("terminal_error", "terminal_error_count"),
    ):
        failure_gauge.add_metric([*run_labels, kind], float(row[column] or 0))
    for kind, column in _TIMESTAMP_KINDS:
        value = row[column]
        if value is not None:
            timestamps_gauge.add_metric([*status_run_labels, kind], float(value))
    _add_stage_values(seconds_gauge, run_labels, row["seconds"])
    _add_stage_values(cpu_gauge, run_labels, row["cpu_seconds"])
    _add_stage_values(thread_cpu_gauge, run_labels, row.get("thread_cpu_seconds"))
    _add_stage_values(calls_gauge, run_labels, row["calls"])
    _add_stage_values(items_gauge, run_labels, row["items"])
    add_iteration_values(
        iteration_seconds_gauge,
        run_labels,
        row["iteration_seconds"],
        stage_allowed=_is_allowed_stage,
    )
    add_iteration_values(
        iteration_db_seconds_gauge,
        run_labels,
        row["iteration_db_seconds"],
        stage_allowed=_is_allowed_stage,
    )
    add_iteration_values(
        iteration_items_gauge,
        run_labels,
        row["iteration_items"],
        stage_allowed=_is_allowed_stage,
    )
    for kind, column in (("start", "rss_start_mb"), ("end", "rss_end_mb"), ("peak", "rss_peak_mb")):
        _add_stage_values(rss_gauge, run_labels, row[column], suffix=[kind])
    _add_stage_values(db_calls_gauge, run_labels, row["db_calls"])
    _add_stage_values(db_seconds_gauge, run_labels, row["db_seconds"])
    _add_source_values(source_gauge, run_labels, row["source"])
    _add_allowed_values(
        runtime_plan_gauge,
        run_labels,
        row["runtime_plan"],
        allowed=_RUNTIME_PLAN_MEASUREMENTS,
    )


def _add_source_values(gauge: GaugeMetricFamily, run_labels: list[str], values: object) -> None:
    _add_allowed_values(gauge, run_labels, values, allowed=_SOURCE_MEASUREMENTS)


def _add_allowed_values(
    gauge: GaugeMetricFamily,
    run_labels: list[str],
    values: object,
    *,
    allowed: frozenset[str],
) -> None:
    if isinstance(values, str):
        try:
            values = json.loads(values)
        except ValueError:
            return
    if not isinstance(values, dict):
        return
    for name, value in values.items():
        if name not in allowed:
            continue
        try:
            numeric = float(value)
            if numeric < 0:
                continue
            gauge.add_metric([*run_labels, name], numeric)
        except (TypeError, ValueError):
            continue


def _safe_stage(value: object) -> str:
    stage = str(value or "")
    return stage if _is_allowed_stage(stage) else ""


def _is_allowed_stage(stage: str) -> bool:
    if stage in _ALLOWED_STAGES:
        return True
    namespace, separator, nested = stage.partition(".")
    if bool(
        separator
        and namespace in {"persist_row_inserts", "stale_cleanup"}
        and nested in _ALLOWED_STAGES
    ):
        return True
    parts = stage.split(".")
    return bool(
        len(parts) == 4
        and parts[:2] == ["runtime", "aggregate_selection"]
        and parts[2] in AGGREGATE_SELECTIONS
        and parts[3] in AGGREGATE_SELECTION_MEASUREMENTS
    )


_TIMESTAMP_KINDS = (
    ("created", "created_at"),
    ("started", "started_at"),
    ("dispatched", "last_dispatched_at"),
    ("claimed", "first_claimed_at"),
    ("heartbeat", "heartbeat_at"),
    ("progress", "progress_at"),
    ("lease_expires", "lease_expires_at"),
    ("dispatch_expires", "dispatch_expires_at"),
    ("deadline", "deadline_at"),
    ("updated", "updated_at"),
    ("completed", "completed_at"),
    ("active_stage_started", "active_stage_started_at"),
    ("active_stage_heartbeat", "active_stage_heartbeat_at"),
)


_registered = False


def register_materialization_stage_collector() -> None:
    global _registered
    if _registered:
        return
    DATABASE_REGISTRY.register(MaterializationStageCollector())
    from backend.core.observability.network_projection_collector import (
        NetworkProjectionCollector,
    )
    from backend.core.observability.property_index_stage_collector import (
        PropertyIndexStageCollector,
    )

    DATABASE_REGISTRY.register(PropertyIndexStageCollector())
    DATABASE_REGISTRY.register(NetworkProjectionCollector())
    _registered = True


__all__ = ["MaterializationStageCollector", "register_materialization_stage_collector"]
