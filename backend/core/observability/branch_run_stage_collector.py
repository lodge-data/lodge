"""Expose per-run project-branch stage timings from the database on ``/metrics``.

Branch workers have no Prometheus ingress, so each run persists cumulative
stage timings in ``progress.stage_timings`` on its row (see
``backend.modules.project_branches.run_stage_timings``). This collector
republishes them with one bounded query: active runs plus the 50 most recent
terminal runs of the last 24 hours.

A merge's post-merge verification (``report.verification``) is exported from
the same rows as ``lodge_branch_merge_verification_differences{run,status}``
(differences plus dangling references; alert on ``status="differences"``) and
``lodge_branch_merge_verification_seconds{run,phase}``.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterator, Mapping
from typing import Any

from prometheus_client.core import GaugeMetricFamily
from prometheus_client.registry import Collector
from sqlalchemy import text

from backend.core.observability.metrics_export import DATABASE_REGISTRY

logger = logging.getLogger(__name__)

_TERMINAL_RUN_LIMIT = 50
_STAGE_PATTERN = re.compile(r"[a-z_]{1,64}")
_QUERY = text(
    f"""
    WITH recent_terminal AS (
        SELECT id
        FROM project_branch_merge_runs
        WHERE status IN ('succeeded', 'failed', 'cancelled')
          AND completed_at >= now() - interval '24 hours'
        ORDER BY completed_at DESC, id DESC
        LIMIT {_TERMINAL_RUN_LIMIT}
    )
    SELECT r.id::text AS run,
           r.action,
           r.status,
           r.stage,
           r.work_units_done,
           extract(epoch FROM r.created_at) AS created_at,
           extract(epoch FROM r.started_at) AS started_at,
           extract(epoch FROM r.first_claimed_at) AS first_claimed_at,
           extract(epoch FROM r.progress_at) AS progress_at,
           extract(epoch FROM r.heartbeat_at) AS heartbeat_at,
           extract(epoch FROM r.completed_at) AS completed_at,
           r.progress->'stage_timings' AS stage_timings,
           r.report->'verification'->>'status' AS verification_status,
           r.report->'verification'->'difference_count' AS verification_differences,
           jsonb_array_length(
               coalesce(r.report->'verification'->'references'->'problems', '[]'::jsonb)
           ) AS verification_reference_problems,
           r.report->'verification'->'seconds' AS verification_seconds
    FROM project_branch_merge_runs r
    WHERE r.status IN ('queued', 'running', 'stalled', 'cancelling')
       OR r.id IN (SELECT id FROM recent_terminal)
    """
)

_STAGE_LABELS = ["run", "action", "stage"]
_STAGE_FIELDS = (
    ("seconds", "lodge_branch_run_stage_seconds", "Cumulative wall seconds per branch run stage."),
    (
        "db_seconds",
        "lodge_branch_run_stage_db_seconds",
        "Database statement seconds attributed to each branch run stage.",
    ),
    (
        "db_calls",
        "lodge_branch_run_stage_db_calls",
        "Database statements attributed to each branch run stage.",
    ),
    (
        "db_max_seconds",
        "lodge_branch_run_stage_db_max_seconds",
        "Longest single database statement in each branch run stage.",
    ),
    (
        "publishes",
        "lodge_branch_run_stage_publishes",
        "Progress publishes (batches) or side calls per branch run stage.",
    ),
    (
        "records",
        "lodge_branch_run_stage_records",
        "Run-level records completed during each branch run stage.",
    ),
)
_TIMESTAMP_KINDS = (
    ("created", "created_at"),
    ("started", "started_at"),
    ("claimed", "first_claimed_at"),
    ("progress", "progress_at"),
    ("heartbeat", "heartbeat_at"),
    ("completed", "completed_at"),
)


class BranchRunStageCollector(Collector):
    def collect(self) -> Iterator[GaugeMetricFamily]:
        stage_gauges = {
            field: GaugeMetricFamily(name, documentation, labels=_STAGE_LABELS)
            for field, name, documentation in _STAGE_FIELDS
        }
        records_gauge = GaugeMetricFamily(
            "lodge_branch_run_records_done",
            "Run-level records completed, labelled with the run's current stage.",
            labels=_STAGE_LABELS,
        )
        timestamps_gauge = GaugeMetricFamily(
            "lodge_branch_run_timestamp_seconds",
            "Branch run lifecycle timestamps as Unix seconds.",
            labels=["run", "action", "status", "kind"],
        )
        verification_gauge = GaugeMetricFamily(
            "lodge_branch_merge_verification_differences",
            "Post-merge verification differences plus dangling references, by status.",
            labels=["run", "status"],
        )
        verification_seconds_gauge = GaugeMetricFamily(
            "lodge_branch_merge_verification_seconds",
            "Seconds each post-merge verification phase took.",
            labels=["run", "phase"],
        )
        gauges = (
            *stage_gauges.values(),
            records_gauge,
            timestamps_gauge,
            verification_gauge,
            verification_seconds_gauge,
        )
        try:
            from backend.app_database import engine

            with engine.connect() as connection:
                rows = connection.execute(_QUERY).mappings().all()
            for row in rows:
                _add_row(row, stage_gauges, records_gauge, timestamps_gauge)
                _add_verification(row, verification_gauge, verification_seconds_gauge)
        except Exception:  # noqa: BLE001 - a scrape must never fail on telemetry
            logger.debug("branch run telemetry query failed", exc_info=True)
            for gauge in gauges:
                gauge.samples.clear()
        yield from gauges


def _add_row(
    row: Mapping[Any, Any],
    stage_gauges: Mapping[str, GaugeMetricFamily],
    records_gauge: GaugeMetricFamily,
    timestamps_gauge: GaugeMetricFamily,
) -> None:
    run = str(row["run"])
    action = str(row["action"] or "")
    records_gauge.add_metric(
        [run, action, _safe_stage(row["stage"])], float(row["work_units_done"] or 0)
    )
    for kind, column in _TIMESTAMP_KINDS:
        value = row[column]
        if value is not None:
            timestamps_gauge.add_metric([run, action, str(row["status"]), kind], float(value))
    timings = row["stage_timings"]
    if isinstance(timings, str):
        try:
            timings = json.loads(timings)
        except ValueError:
            return
    if not isinstance(timings, Mapping):
        return
    for field, gauge in stage_gauges.items():
        values = timings.get(field)
        if not isinstance(values, Mapping):
            continue
        for stage, value in values.items():
            if not _STAGE_PATTERN.fullmatch(str(stage)):
                continue
            try:
                gauge.add_metric([run, action, str(stage)], float(value))
            except (TypeError, ValueError):
                continue


def _add_verification(
    row: Mapping[Any, Any],
    differences_gauge: GaugeMetricFamily,
    seconds_gauge: GaugeMetricFamily,
) -> None:
    status = row.get("verification_status")
    if not status or not _STAGE_PATTERN.fullmatch(str(status)):
        return
    run = str(row["run"])
    try:
        found = int(row.get("verification_differences") or 0) + int(
            row.get("verification_reference_problems") or 0
        )
    except (TypeError, ValueError):
        found = 0
    differences_gauge.add_metric([run, str(status)], float(found))
    seconds = row.get("verification_seconds")
    if isinstance(seconds, str):
        try:
            seconds = json.loads(seconds)
        except ValueError:
            return
    if isinstance(seconds, Mapping):
        for phase, value in seconds.items():
            if _STAGE_PATTERN.fullmatch(str(phase)):
                try:
                    seconds_gauge.add_metric([run, str(phase)], float(value))
                except (TypeError, ValueError):
                    continue


def _safe_stage(value: object) -> str:
    stage = str(value or "")
    return stage if _STAGE_PATTERN.fullmatch(stage) else ""


_registered = False


def register_branch_run_stage_collector() -> None:
    global _registered
    if _registered:
        return
    DATABASE_REGISTRY.register(BranchRunStageCollector())
    _registered = True


__all__ = ["BranchRunStageCollector", "register_branch_run_stage_collector"]
