"""Expose Main compaction progress from the run rows on ``/metrics``.

Compaction runs in a worker with no Prometheus ingress, so each run persists
rows relabelled and remaining per table, its rate, ETA, throttle time, pacing
decisions and stage timings in ``progress`` (``backend.workers.main_compaction``). This collector
republishes them with one bounded query: live runs plus the 20 most recent
terminal runs of the last 24 hours.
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

_NAME = re.compile(r"[a-z_]{1,64}")
_QUERY = text(
    """
    WITH recent_terminal AS (
        SELECT id FROM project_main_compaction_runs
        WHERE status IN ('completed', 'failed', 'cancelled', 'paused')
          AND completed_at >= now() - interval '24 hours'
        ORDER BY completed_at DESC, id DESC
        LIMIT 20
    )
    SELECT r.id::text AS run, r.branch_id::text AS member, r.status, r.work_units_done,
           extract(epoch FROM r.progress_at) AS progress_at, r.progress
    FROM project_main_compaction_runs r
    WHERE r.status IN ('queued', 'running', 'stalled')
       OR r.id IN (SELECT id FROM recent_terminal)
    """
)


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


class MainCompactionCollector(Collector):
    def collect(self) -> Iterator[GaugeMetricFamily]:
        rows_gauge = GaugeMetricFamily(
            "lodge_main_compaction_rows",
            "Member rows relabelled to base, or still carrying the member label, per table.",
            labels=["run", "member", "table", "kind"],
        )
        run_gauges = {
            "rows_per_second": GaugeMetricFamily(
                "lodge_main_compaction_rows_per_second",
                "Rows relabelled per second by this run.",
                labels=["run", "member", "status"],
            ),
            "eta_seconds": GaugeMetricFamily(
                "lodge_main_compaction_eta_seconds",
                "Seconds until the member is fully relabelled at this run's rate.",
                labels=["run", "member", "status"],
            ),
            "throttled_seconds": GaugeMetricFamily(
                "lodge_main_compaction_throttled_seconds",
                "Seconds this run slept or paused for its IOPS ceiling or database pressure.",
                labels=["run", "member", "status"],
            ),
        }
        pacing_gauges = {
            "iops": GaugeMetricFamily(
                "lodge_main_compaction_iops",
                "The run's IOPS ceiling and the budget pressure has scaled it to.",
                labels=["run", "member", "kind"],
            ),
            "batch_rows": GaugeMetricFamily(
                "lodge_main_compaction_batch_rows",
                "Rows the run's next relabel batch may take.",
                labels=["run", "member"],
            ),
            "pressure": GaugeMetricFamily(
                "lodge_main_compaction_pressure",
                "The last database pressure reading: io_waiting and active backends, "
                "blks_read_per_second (not compaction's own), probe_ms.",
                labels=["run", "member", "signal"],
            ),
            "reasons": GaugeMetricFamily(
                "lodge_main_compaction_throttled_reason_seconds",
                "Seconds throttled per reason: ceiling, a pressure signal, or no_reading.",
                labels=["run", "member", "reason"],
            ),
        }
        stage_gauge = GaugeMetricFamily(
            "lodge_main_compaction_stage_seconds",
            "Cumulative wall seconds per compaction stage.",
            labels=["run", "member", "stage"],
        )
        gauges = (rows_gauge, *run_gauges.values(), stage_gauge, *pacing_gauges.values())
        try:
            from backend.app_database import engine

            with engine.connect() as connection:
                rows = connection.execute(_QUERY).mappings().all()
            for row in rows:
                _add_row(row, rows_gauge, run_gauges, stage_gauge, pacing_gauges)
        except Exception:  # noqa: BLE001 - a scrape must never fail on telemetry
            logger.debug("main compaction telemetry query failed", exc_info=True)
            for gauge in gauges:
                gauge.samples.clear()
        yield from gauges


def _add_named(gauge: GaugeMetricFamily, labels: list[str], values: Any) -> None:
    """One sample per ``name: number`` of ``values``, the name as the last label."""

    if not isinstance(values, Mapping):
        return
    for name, value in values.items():
        number = _number(value)
        if _NAME.fullmatch(str(name)) and number is not None:
            gauge.add_metric([*labels, str(name)], number)


def _add_row(
    row: Mapping[Any, Any],
    rows_gauge: GaugeMetricFamily,
    run_gauges: Mapping[str, GaugeMetricFamily],
    stage_gauge: GaugeMetricFamily,
    pacing_gauges: Mapping[str, GaugeMetricFamily],
) -> None:
    run, member, status = str(row["run"]), str(row["member"]), str(row["status"])
    progress = row["progress"]
    if isinstance(progress, str):
        try:
            progress = json.loads(progress)
        except ValueError:
            return
    if not isinstance(progress, Mapping):
        return
    tables = progress.get("tables")
    if isinstance(tables, Mapping):
        for table, counts in tables.items():
            if not _NAME.fullmatch(str(table)) or not isinstance(counts, Mapping):
                continue
            for kind in ("relabelled", "remaining"):
                value = _number(counts.get(kind))
                if value is not None:
                    rows_gauge.add_metric([run, member, str(table), kind], value)
    for field, gauge in run_gauges.items():
        value = _number(progress.get(field))
        if value is not None:
            gauge.add_metric([run, member, status], value)
    timings = progress.get("stage_timings")
    if isinstance(timings, Mapping):
        _add_named(stage_gauge, [run, member], timings.get("seconds"))
    pacing = progress.get("pacing")
    if isinstance(pacing, Mapping):
        _add_named(
            pacing_gauges["iops"],
            [run, member],
            {"ceiling": pacing.get("ceiling_iops"), "budget": pacing.get("budget_iops")},
        )
        batch_rows = _number(pacing.get("batch_rows"))
        if batch_rows is not None:
            pacing_gauges["batch_rows"].add_metric([run, member], batch_rows)
        _add_named(pacing_gauges["pressure"], [run, member], pacing.get("pressure"))
        _add_named(pacing_gauges["reasons"], [run, member], pacing.get("throttled_seconds"))


_registered = False


def register_main_compaction_collector() -> None:
    global _registered
    if _registered:
        return
    DATABASE_REGISTRY.register(MainCompactionCollector())
    _registered = True


__all__ = ["MainCompactionCollector", "register_main_compaction_collector"]
