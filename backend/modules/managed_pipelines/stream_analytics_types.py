"""Shared config, state, and result types for the stream analytics runtime."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime
from typing import Any

_STATIC_INPUT_KEY = "__static_input__"
_ENTITY_COLUMNS = (
    "symbol",
    "ticker",
    "product_id",
    "instrument",
    "market",
    "asset",
    "entity",
    "entity_id",
    "id",
    "name",
)
_TIME_COLUMNS = ("observed_at", "event_time", "timestamp", "datetime", "date", "time")
_VALUE_COLUMNS = ("price", "value", "close", "amount", "score", "metric")
_MAX_ENTITY_OUTPUTS = 1000
_OUTPUT_COLUMNS = {
    "stream_normalized": [
        "entity",
        "observed_at",
        "value",
        "source",
        "source_row",
    ],
    "stream_signals": [
        "entity",
        "rows_seen",
        "latest_observed_at",
        "latest_value",
        "first_value",
        "period_change",
        "rolling_mean",
        "rolling_stddev",
        "latest_zscore",
        "rolling_volatility",
        "max_drawdown",
        "anomaly_count",
        "anomaly_score",
        "signal",
    ],
    "stream_anomalies": [
        "entity",
        "observed_at",
        "value",
        "zscore",
        "baseline_mean",
        "baseline_stddev",
        "source",
        "issue",
    ],
    "stream_telemetry": ["metric", "value", "detail"],
    "stream_surveillance": [
        "entity",
        "issue_type",
        "severity",
        "observed_at",
        "value",
        "detail",
    ],
    "stream_risk_feed": [
        "entity",
        "latest_observed_at",
        "latest_value",
        "period_change",
        "max_drawdown",
        "rolling_volatility",
        "anomaly_score",
        "signal",
        "what_changed",
    ],
    "stream_divergence_feed": [
        "entity",
        "reference_entity",
        "latest_observed_at",
        "reference_observed_at",
        "entity_period_change",
        "reference_period_change",
        "divergence",
        "divergence_score",
        "signal",
        "what_changed",
    ],
}


@dataclass
class StreamAnalyticsConfig:
    entity_column: str | None = None
    time_column: str | None = None
    value_column: str | None = None
    window_size: int = 128
    window_seconds: int | None = None
    zscore_threshold: float = 3.0
    drift_threshold: float = 0.05
    progress_every_rows: int = 5000
    include_risk_feed: bool = False
    risk_feed_limit: int = 25
    include_divergence_feed: bool = False
    divergence_reference_entities: tuple[str, ...] = ()
    divergence_feed_limit: int = 25
    include_surveillance_feed: bool = False
    expected_entities: tuple[str, ...] = ()
    stale_after_seconds: int = 300
    quiet_period_seconds: int = 60
    duplicate_key_columns: tuple[str, ...] = ()


@dataclass
class EntityState:
    values: deque[float]
    timed_values: deque[tuple[datetime, float]]
    count: int = 0
    first_value: float | None = None
    latest_value: float | None = None
    latest_time: str | None = None
    latest_datetime: datetime | None = None
    previous_datetime: datetime | None = None
    max_gap_seconds: float = 0.0
    duplicate_count: int = 0
    peak_value: float | None = None
    max_drawdown: float = 0.0
    anomaly_count: int = 0
    anomaly_score: float = 0.0


@dataclass
class StreamAnalyticsResult:
    normalized_rows: list[dict[str, Any]]
    signal_rows: list[dict[str, Any]]
    anomaly_rows: list[dict[str, Any]]
    telemetry_rows: list[dict[str, Any]]
    surveillance_rows: list[dict[str, Any]]
    risk_feed_rows: list[dict[str, Any]]
    divergence_feed_rows: list[dict[str, Any]]
    processed_rows: int
    skipped_rows: int
    entity_count: int
    source_count: int
