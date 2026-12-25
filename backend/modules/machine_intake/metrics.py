"""Prometheus series for the intake worker. Per-source detail lives in the source's
health columns; these series are for fleet-wide alerting."""

from __future__ import annotations

from typing import TYPE_CHECKING

from prometheus_client import Counter, Gauge, Histogram

if TYPE_CHECKING:
    from backend.modules.machine_intake.ingest import BatchResult

MESSAGES = Counter(
    "lodge_machine_intake_messages_total",
    "Messages received by the machine intake, by outcome.",
    ["outcome"],
)
ROWS_WRITTEN = Counter(
    "lodge_machine_intake_rows_total",
    "Interpreted rows appended to machine telemetry stream tables.",
)
UNMAPPED_METRICS = Counter(
    "lodge_machine_intake_unmapped_metrics_total",
    "Sparkplug metrics received that no field of the source's mapping names.",
)
INVALID_VALUES = Counter(
    "lodge_machine_intake_invalid_values_total",
    "Values dropped because they could not be read as their mapped type.",
)
BATCH_SECONDS = Histogram(
    "lodge_machine_intake_batch_seconds",
    "Time to decode, interpret and retain one received batch.",
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60),
)
BATCH_FAILURES = Counter(
    "lodge_machine_intake_batch_failures_total",
    "Batches that could not be retained or applied, by stage.",
    ["stage"],
)
QUEUE_DEPTH = Gauge(
    "lodge_machine_intake_queue_depth",
    "Messages waiting between the broker connections and the writer, across all sources.",
)
CONNECTIONS = Gauge(
    "lodge_machine_intake_connections",
    "Broker connections held by this worker, by state.",
    ["state"],
)


def record_batch(result: BatchResult, seconds: float) -> None:
    for outcome in ("accepted", "duplicate", "ignored", "rejected"):
        count = result.count(outcome)
        if count:
            MESSAGES.labels(outcome=outcome).inc(count)
    UNMAPPED_METRICS.inc(result.unmapped_metrics)
    INVALID_VALUES.inc(result.invalid_values)
    BATCH_SECONDS.observe(seconds)


__all__ = [
    "BATCH_FAILURES",
    "BATCH_SECONDS",
    "CONNECTIONS",
    "INVALID_VALUES",
    "MESSAGES",
    "QUEUE_DEPTH",
    "ROWS_WRITTEN",
    "UNMAPPED_METRICS",
    "record_batch",
]
