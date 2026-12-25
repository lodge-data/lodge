"""Column resolution, parsing, and numeric helpers for stream analytics."""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

from backend.modules.managed_pipelines.service import ManagedPipelineValidationError
from backend.modules.managed_pipelines.stream_analytics_types import (
    EntityState,
    StreamAnalyticsConfig,
)


def _asset_columns(asset: dict[str, Any], rows: list[Any]) -> list[str]:
    raw_columns = asset.get("columns") or asset.get("preview_columns")
    if isinstance(raw_columns, list):
        columns = [str(column) for column in raw_columns if str(column)]
        if columns:
            return columns
    return _columns_for_rows([row for row in rows if isinstance(row, dict)])


def _columns_for_rows(rows: list[dict[str, Any]]) -> list[str]:
    columns: list[str] = []
    seen: set[str] = set()
    for row in rows:
        for key in row:
            if key in seen:
                continue
            seen.add(key)
            columns.append(key)
    return columns


def _resolve_column(
    configured: str | None,
    columns: Iterable[str],
    candidates: tuple[str, ...],
) -> str | None:
    available = {column.lower(): column for column in columns}
    if configured:
        matched = available.get(configured.lower())
        if matched:
            return matched
    for candidate in candidates:
        if candidate.lower() in available:
            return available[candidate.lower()]
    return None


def _duplicate_key(
    row: dict[str, Any],
    *,
    entity: str,
    observed_at: str | None,
    value: float,
    source: str,
    config: StreamAnalyticsConfig,
) -> tuple[Any, ...]:
    if config.duplicate_key_columns:
        return tuple(row.get(column) for column in config.duplicate_key_columns)
    return (source, entity, observed_at, value)


def _entity_value(row: dict[str, Any], column: str | None) -> str:
    if column and row.get(column) not in (None, ""):
        return str(row.get(column))
    return "stream"


def _time_value(row: dict[str, Any], column: str | None) -> str | None:
    if not column:
        return None
    raw = row.get(column)
    if raw in (None, ""):
        return None
    return str(raw)


def _parse_observed_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    raw = value.strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = f"{raw[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _rolling_values(
    state: EntityState,
    config: StreamAnalyticsConfig,
    observed_dt: datetime | None,
) -> list[float]:
    if config.window_seconds is None or observed_dt is None:
        return list(state.values)
    cutoff = observed_dt - timedelta(seconds=config.window_seconds)
    while state.timed_values and state.timed_values[0][0] < cutoff:
        state.timed_values.popleft()
    return [value for _, value in state.timed_values]


def _latest_signal_values(
    state: EntityState,
    config: StreamAnalyticsConfig,
) -> list[float]:
    if config.window_seconds is None or not state.timed_values:
        return list(state.values)
    latest_observed_at = state.timed_values[-1][0]
    cutoff = latest_observed_at - timedelta(seconds=config.window_seconds)
    return [value for observed_at, value in state.timed_values if observed_at >= cutoff]


def _number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def _mean(values: list[float]) -> float | None:
    if not values:
        return None
    return sum(values) / len(values)


def _stddev(values: list[float], mean: float | None) -> float | None:
    if mean is None or len(values) < 2:
        return None
    variance = sum((value - mean) ** 2 for value in values) / (len(values) - 1)
    return math.sqrt(variance)


def _optional_string(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


def _string_tuple(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        stripped = value.strip()
        return (stripped,) if stripped else ()
    if not isinstance(value, list):
        raise ManagedPipelineValidationError(
            "divergence reference entities must be a list of strings"
        )
    references: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise ManagedPipelineValidationError(
                "divergence reference entities must be strings"
            )
        stripped = item.strip()
        if stripped:
            references.append(stripped)
    return tuple(references)


def _bounded_int(value: Any, *, default: int, minimum: int, maximum: int) -> int:
    if value is None:
        return default
    if not isinstance(value, int) or isinstance(value, bool):
        raise ManagedPipelineValidationError("stream analytics integer settings must be integers")
    if value < minimum or value > maximum:
        raise ManagedPipelineValidationError(
            f"stream analytics integer settings must be between {minimum} and {maximum}"
        )
    return value


def _bounded_optional_int(value: Any, *, minimum: int, maximum: int) -> int | None:
    if value is None:
        return None
    return _bounded_int(value, default=minimum, minimum=minimum, maximum=maximum)


def _bounded_float(value: Any, *, default: float, minimum: float) -> float:
    if value is None:
        return default
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise ManagedPipelineValidationError("stream analytics numeric settings must be numbers")
    parsed = float(value)
    if not math.isfinite(parsed) or parsed < minimum:
        raise ManagedPipelineValidationError(
            f"stream analytics numeric settings must be at least {minimum}"
        )
    return parsed
