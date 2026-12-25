"""Generic platform metering.

Foundation layer for cross-cutting usage measurement. This layer
ships the model + write/read helpers + canonical metric set.
Higher layers wire emission hooks, enforce quotas, surface
dashboards, drive admin reports, and integrate billing on top of
this stream.
"""

from backend.modules.metering.service import (
    CANONICAL_METRICS,
    METRIC_ACTIVE_USERS,
    METRIC_API_CALLS,
    METRIC_COMPUTE_MS,
    METRIC_DATABASE_BYTES,
    METRIC_EXTERNAL_PROVIDER_REQUESTS,
    METRIC_KIND,
    METRIC_LLM_TOKENS_INPUT,
    METRIC_LLM_TOKENS_OUTPUT,
    METRIC_STORAGE_BYTES,
    MetricKind,
    UnknownMetricError,
    aggregate_usage,
    latest_usage,
    record_usage,
)

__all__ = [
    "METRIC_ACTIVE_USERS",
    "METRIC_API_CALLS",
    "METRIC_COMPUTE_MS",
    "METRIC_DATABASE_BYTES",
    "METRIC_EXTERNAL_PROVIDER_REQUESTS",
    "METRIC_LLM_TOKENS_INPUT",
    "METRIC_LLM_TOKENS_OUTPUT",
    "METRIC_STORAGE_BYTES",
    "CANONICAL_METRICS",
    "METRIC_KIND",
    "MetricKind",
    "UnknownMetricError",
    "aggregate_usage",
    "latest_usage",
    "record_usage",
]
