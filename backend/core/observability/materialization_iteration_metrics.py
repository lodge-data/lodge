"""Prometheus helpers for bounded per-iteration materialization extrema."""

from __future__ import annotations

import json
from collections.abc import Callable

from prometheus_client.core import GaugeMetricFamily


def iteration_gauges(stage_labels: list[str]) -> tuple[GaugeMetricFamily, ...]:
    labels = [*stage_labels, "kind"]
    return (
        GaugeMetricFamily(
            "lodge_materialization_run_stage_iteration_seconds",
            "Per-call wall-clock extrema for repeated materialization stages.",
            labels=labels,
        ),
        GaugeMetricFamily(
            "lodge_materialization_run_stage_iteration_db_seconds",
            "Per-call database-time extrema for repeated materialization stages.",
            labels=labels,
        ),
        GaugeMetricFamily(
            "lodge_materialization_run_stage_iteration_items",
            "Per-call logical-item extrema for repeated materialization stages.",
            labels=labels,
        ),
    )


def add_iteration_values(
    gauge: GaugeMetricFamily,
    run_labels: list[str],
    values: object,
    *,
    stage_allowed: Callable[[str], bool],
) -> None:
    if isinstance(values, str):
        try:
            values = json.loads(values)
        except ValueError:
            return
    if not isinstance(values, dict):
        return
    kinds = ("first", "min", "max", "last")
    for stage, samples in values.items():
        if not stage_allowed(str(stage)) or not isinstance(samples, list):
            continue
        if len(samples) != len(kinds):
            continue
        for kind, value in zip(kinds, samples, strict=True):
            try:
                gauge.add_metric([*run_labels, str(stage), kind], float(value))
            except (TypeError, ValueError):
                continue
