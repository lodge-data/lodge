"""Signal, surveillance, risk, and divergence row computation for stream analytics."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from backend.modules.managed_pipelines.stream_analytics_helpers import (
    _latest_signal_values,
    _mean,
    _stddev,
)
from backend.modules.managed_pipelines.stream_analytics_types import (
    _MAX_ENTITY_OUTPUTS,
    EntityState,
    StreamAnalyticsConfig,
)


def _signal_rows(
    states: dict[str, EntityState],
    config: StreamAnalyticsConfig,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for entity, state in states.items():
        values = _latest_signal_values(state, config)
        mean = _mean(values) or 0.0
        stddev = _stddev(values, mean) or 0.0
        latest = state.latest_value or 0.0
        first = state.first_value or latest
        pct_change = 0.0 if first == 0 else (latest / first) - 1
        zscore = 0.0 if stddev == 0 else (latest - mean) / stddev
        volatility = 0.0 if mean == 0 else stddev / abs(mean)
        signal = _signal_label(
            zscore=zscore,
            pct_change=pct_change,
            drawdown=state.max_drawdown,
            anomaly_count=state.anomaly_count,
            config=config,
        )
        rows.append(
            {
                "entity": entity,
                "rows_seen": state.count,
                "latest_observed_at": state.latest_time,
                "latest_value": round(latest, 8),
                "first_value": round(first, 8),
                "period_change": round(pct_change, 8),
                "rolling_mean": round(mean, 8),
                "rolling_stddev": round(stddev, 8),
                "latest_zscore": round(zscore, 8),
                "rolling_volatility": round(volatility, 8),
                "max_drawdown": round(state.max_drawdown, 8),
                "anomaly_count": state.anomaly_count,
                "anomaly_score": round(max(state.anomaly_score, abs(zscore)), 8),
                "signal": signal,
            }
        )
    return sorted(rows, key=lambda row: row["anomaly_score"], reverse=True)[:_MAX_ENTITY_OUTPUTS]


def _risk_feed_rows(
    signal_rows: list[dict[str, Any]],
    config: StreamAnalyticsConfig,
) -> list[dict[str, Any]]:
    if not config.include_risk_feed:
        return []
    ranked = sorted(
        signal_rows,
        key=lambda row: (
            float(row.get("anomaly_score") or 0),
            abs(float(row.get("period_change") or 0)),
            float(row.get("max_drawdown") or 0),
        ),
        reverse=True,
    )
    rows: list[dict[str, Any]] = []
    for row in ranked[: config.risk_feed_limit]:
        rows.append(
            {
                "entity": row.get("entity"),
                "latest_observed_at": row.get("latest_observed_at"),
                "latest_value": row.get("latest_value"),
                "period_change": row.get("period_change"),
                "max_drawdown": row.get("max_drawdown"),
                "rolling_volatility": row.get("rolling_volatility"),
                "anomaly_score": row.get("anomaly_score"),
                "signal": row.get("signal"),
                "what_changed": _risk_change_summary(row),
            }
        )
    return rows


def _surveillance_rows(
    states: dict[str, EntityState],
    config: StreamAnalyticsConfig,
) -> list[dict[str, Any]]:
    if not config.include_surveillance_feed:
        return []
    rows: list[dict[str, Any]] = []
    now = datetime.now(timezone.utc)
    expected = set(config.expected_entities) or set(states.keys())
    for entity in sorted(expected):
        state = states.get(entity)
        if state is None:
            rows.append(
                {
                    "entity": entity,
                    "issue_type": "missing_symbol",
                    "severity": "critical",
                    "observed_at": None,
                    "value": None,
                    "detail": "Expected entity did not appear in the analyzed stream.",
                }
            )
            continue
        latest_dt = state.latest_datetime
        age_seconds = (now - latest_dt).total_seconds() if latest_dt is not None else None
        if age_seconds is not None and age_seconds > config.stale_after_seconds:
            rows.append(
                {
                    "entity": entity,
                    "issue_type": "stale_feed",
                    "severity": "warning",
                    "observed_at": state.latest_time,
                    "value": state.latest_value,
                    "detail": (
                        f"Latest row is {int(age_seconds)} seconds old, above "
                        f"the {config.stale_after_seconds}-second threshold."
                    ),
                }
            )
        else:
            rows.append(
                {
                    "entity": entity,
                    "issue_type": "stale_feed",
                    "severity": "ok",
                    "observed_at": state.latest_time,
                    "value": state.latest_value,
                    "detail": "Latest row is within the configured freshness threshold.",
                }
            )
        if state.duplicate_count:
            rows.append(
                {
                    "entity": entity,
                    "issue_type": "duplicate_rows",
                    "severity": "warning",
                    "observed_at": state.latest_time,
                    "value": state.duplicate_count,
                    "detail": f"Detected {state.duplicate_count} duplicate stream rows.",
                }
            )
        else:
            rows.append(
                {
                    "entity": entity,
                    "issue_type": "duplicate_rows",
                    "severity": "ok",
                    "observed_at": state.latest_time,
                    "value": 0,
                    "detail": "No duplicate stream rows detected.",
                }
            )
        if state.anomaly_count:
            rows.append(
                {
                    "entity": entity,
                    "issue_type": "sudden_jump",
                    "severity": "warning",
                    "observed_at": state.latest_time,
                    "value": round(state.anomaly_score, 8),
                    "detail": "Observed rows exceeded the rolling jump threshold.",
                }
            )
        else:
            rows.append(
                {
                    "entity": entity,
                    "issue_type": "sudden_jump",
                    "severity": "ok",
                    "observed_at": state.latest_time,
                    "value": 0,
                    "detail": "No rows exceeded the rolling jump threshold.",
                }
            )
        if state.max_gap_seconds >= config.quiet_period_seconds:
            rows.append(
                {
                    "entity": entity,
                    "issue_type": "quiet_period",
                    "severity": "warning",
                    "observed_at": state.latest_time,
                    "value": round(state.max_gap_seconds, 3),
                    "detail": (
                        f"Longest observed gap was {state.max_gap_seconds:.3f} seconds, "
                        f"above the {config.quiet_period_seconds}-second threshold."
                    ),
                }
            )
        else:
            rows.append(
                {
                    "entity": entity,
                    "issue_type": "quiet_period",
                    "severity": "ok",
                    "observed_at": state.latest_time,
                    "value": round(state.max_gap_seconds, 3),
                    "detail": "No unusually quiet period detected.",
                }
            )
    return rows


def _risk_change_summary(row: dict[str, Any]) -> str:
    signal = str(row.get("signal") or "normal")
    if signal == "statistical_breakout":
        return "Latest price is unusual versus the rolling baseline."
    if signal == "drawdown_regime":
        return "Latest price is below the recent peak by the configured threshold."
    if signal == "drift_regime":
        return "Latest price moved materially versus the first observed value."
    return "No material movement beyond configured thresholds."


def _divergence_feed_rows(
    signal_rows: list[dict[str, Any]],
    config: StreamAnalyticsConfig,
) -> list[dict[str, Any]]:
    if not config.include_divergence_feed:
        return []
    if not signal_rows:
        return []
    references = _reference_signal_rows(signal_rows, config.divergence_reference_entities)
    if not references:
        return []
    reference = references[0]
    reference_entity = str(reference.get("entity") or "")
    reference_change = float(reference.get("period_change") or 0.0)
    rows: list[dict[str, Any]] = []
    for row in signal_rows:
        entity = str(row.get("entity") or "")
        if not entity or entity == reference_entity:
            continue
        entity_change = float(row.get("period_change") or 0.0)
        divergence = entity_change - reference_change
        score = abs(divergence)
        signal = (
            "meaningful_divergence"
            if score >= config.drift_threshold
            else "tracking_reference"
        )
        rows.append(
            {
                "entity": entity,
                "reference_entity": reference_entity,
                "latest_observed_at": row.get("latest_observed_at"),
                "reference_observed_at": reference.get("latest_observed_at"),
                "entity_period_change": round(entity_change, 8),
                "reference_period_change": round(reference_change, 8),
                "divergence": round(divergence, 8),
                "divergence_score": round(score, 8),
                "signal": signal,
                "what_changed": _divergence_change_summary(
                    entity=entity,
                    reference_entity=reference_entity,
                    divergence=divergence,
                    threshold=config.drift_threshold,
                ),
            }
        )
    return sorted(rows, key=lambda row: row["divergence_score"], reverse=True)[
        : config.divergence_feed_limit
    ]


def _reference_signal_rows(
    signal_rows: list[dict[str, Any]],
    configured_references: tuple[str, ...],
) -> list[dict[str, Any]]:
    if configured_references:
        wanted = {reference.upper() for reference in configured_references}
        matched = [
            row
            for row in signal_rows
            if str(row.get("entity") or "").upper() in wanted
        ]
        if matched:
            return matched
    return sorted(
        signal_rows,
        key=lambda row: str(row.get("entity") or ""),
    )[:1]


def _divergence_change_summary(
    *,
    entity: str,
    reference_entity: str,
    divergence: float,
    threshold: float,
) -> str:
    if abs(divergence) < threshold:
        return f"{entity} is moving in line with {reference_entity}."
    direction = "outpaced" if divergence > 0 else "lagged"
    return f"{entity} {direction} {reference_entity} by more than the configured threshold."


def _signal_label(
    *,
    zscore: float,
    pct_change: float,
    drawdown: float,
    anomaly_count: int,
    config: StreamAnalyticsConfig,
) -> str:
    if anomaly_count > 0 or abs(zscore) >= config.zscore_threshold:
        return "statistical_breakout"
    if drawdown >= config.drift_threshold:
        return "drawdown_regime"
    if abs(pct_change) >= config.drift_threshold:
        return "drift_regime"
    return "normal"
