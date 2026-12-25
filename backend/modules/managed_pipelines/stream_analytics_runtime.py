"""Streaming analytics runtime for managed-pipeline event streams."""

from __future__ import annotations

import uuid
from collections import defaultdict, deque
from datetime import datetime, timezone
from typing import Any, Optional

from sqlmodel import Session

import backend.modules.managed_pipelines.events as _events
import backend.modules.managed_pipelines.graph.execution as _execution_graph
import backend.modules.managed_pipelines.runs.state as _run_state
from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.service import (
    ManagedPipelineValidationError,
    get_pipeline_run,
)
from backend.modules.managed_pipelines.stream_analytics_helpers import (
    _asset_columns,
    _bounded_float,
    _bounded_int,
    _bounded_optional_int,
    _duplicate_key,
    _entity_value,
    _mean,
    _number,
    _optional_string,
    _parse_observed_datetime,
    _resolve_column,
    _rolling_values,
    _stddev,
    _string_tuple,
    _time_value,
)
from backend.modules.managed_pipelines.stream_analytics_io import (
    _datatable_output as _datatable_output,
)
from backend.modules.managed_pipelines.stream_analytics_io import (
    _hydrate_asset_rows as _hydrate_asset_rows,
)
from backend.modules.managed_pipelines.stream_analytics_io import (
    _output_assets,
    _stream_input_assets,
)
from backend.modules.managed_pipelines.stream_analytics_signals import (
    _divergence_feed_rows,
    _risk_feed_rows,
    _signal_rows,
    _surveillance_rows,
)
from backend.modules.managed_pipelines.stream_analytics_types import (
    _ENTITY_COLUMNS,
    _MAX_ENTITY_OUTPUTS,
    _TIME_COLUMNS,
    _VALUE_COLUMNS,
    EntityState,
    StreamAnalyticsResult,
)
from backend.modules.managed_pipelines.stream_analytics_types import (
    StreamAnalyticsConfig as StreamAnalyticsConfig,
)


def dispatch_stream_analytics_node(
    session: Session,
    *,
    project: Project,
    definition_node: _execution_graph.ExecutionNode,
    run_node: ManagedPipelineRunNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
    actor_id: Optional[uuid.UUID],
    now: datetime,
) -> None:
    del actor_id
    config = _stream_config(definition_node.config or {})
    run = get_pipeline_run(session, project=project, run_id=run_node.run_id)
    _run_state.mark_node_running(run_node, now)
    run_node.counts = {
        "phase": "analyzing",
        "phase_label": "Analyzing stream",
        "window_size": config.window_size,
        "window_seconds": config.window_seconds,
    }
    session.add(run_node)
    session.flush()
    _events.emit_node_progress(
        session,
        run,
        run_node,
        phase="analyzing",
        phase_label="Analyzing stream",
        message="Computing rolling stream analytics",
        counts=run_node.counts,
        now=now,
    )
    session.flush()
    session.commit()

    input_assets = _stream_input_assets(session, project, definition_node, run_nodes)
    result = analyze_stream_assets(
        input_assets,
        config=config,
        run_id=run_node.run_id,
        node_key=run_node.node_key,
    )
    outputs = _output_assets(
        session,
        project,
        definition_node,
        run_node,
        result,
    )
    _run_state.mark_node_succeeded(
        run_node,
        now=datetime.now(timezone.utc),
        counts={
            "phase": "complete",
            "phase_label": "Stream analytics complete",
            "processed_rows": result.processed_rows,
            "skipped_rows": result.skipped_rows,
            "entity_count": result.entity_count,
            "anomaly_count": len(result.anomaly_rows),
            "source_count": result.source_count,
            "window_size": config.window_size,
            "window_seconds": config.window_seconds,
        },
        output_assets=outputs,
    )
    session.add(run_node)
    session.flush()


def analyze_stream_assets(
    input_assets: list[dict[str, Any]],
    *,
    config: StreamAnalyticsConfig,
    run_id: uuid.UUID | None = None,
    node_key: str | None = None,
) -> StreamAnalyticsResult:
    if not input_assets:
        raise ManagedPipelineValidationError(
            "stream analytics requires input assets or upstream outputs"
        )
    states: dict[str, EntityState] = defaultdict(
        lambda: EntityState(
            values=deque(maxlen=config.window_size),
            timed_values=deque(maxlen=10000 if config.window_seconds else config.window_size),
        )
    )
    normalized_rows: list[dict[str, Any]] = []
    anomaly_rows: list[dict[str, Any]] = []
    processed = 0
    skipped = 0
    source_count = 0
    seen_duplicate_keys: set[tuple[Any, ...]] = set()
    for asset in input_assets:
        rows = asset.get("rows")
        if not isinstance(rows, list):
            continue
        source_count += 1
        columns = _asset_columns(asset, rows)
        entity_column = _resolve_column(config.entity_column, columns, _ENTITY_COLUMNS)
        time_column = _resolve_column(config.time_column, columns, _TIME_COLUMNS)
        value_column = _resolve_column(config.value_column, columns, _VALUE_COLUMNS)
        if value_column is None:
            skipped += len(rows)
            continue
        for row in rows:
            if not isinstance(row, dict):
                skipped += 1
                continue
            value = _number(row.get(value_column))
            if value is None:
                skipped += 1
                continue
            entity = _entity_value(row, entity_column)
            observed_at = _time_value(row, time_column)
            observed_dt = _parse_observed_datetime(observed_at)
            source = asset.get("display_name") or asset.get("source_path") or "input"
            state = states[entity]
            duplicate_key = _duplicate_key(
                row,
                entity=entity,
                observed_at=observed_at,
                value=value,
                source=source,
                config=config,
            )
            if duplicate_key in seen_duplicate_keys:
                state.duplicate_count += 1
            else:
                seen_duplicate_keys.add(duplicate_key)
            previous_values = _rolling_values(state, config, observed_dt)
            mean = _mean(previous_values)
            stddev = _stddev(previous_values, mean)
            zscore = (
                0.0 if mean is None or stddev is None or stddev == 0 else (value - mean) / stddev
            )
            state.count += 1
            if state.first_value is None:
                state.first_value = value
            state.latest_value = value
            state.latest_time = observed_at
            if observed_dt is not None:
                if state.previous_datetime is not None:
                    gap = (observed_dt - state.previous_datetime).total_seconds()
                    if gap > 0:
                        state.max_gap_seconds = max(state.max_gap_seconds, gap)
                state.previous_datetime = observed_dt
                if state.latest_datetime is None or observed_dt >= state.latest_datetime:
                    state.latest_datetime = observed_dt
            state.peak_value = value if state.peak_value is None else max(state.peak_value, value)
            if state.peak_value:
                drawdown = (state.peak_value - value) / abs(state.peak_value)
                state.max_drawdown = max(state.max_drawdown, drawdown)
            state.values.append(value)
            if observed_dt is not None:
                state.timed_values.append((observed_dt, value))
            processed += 1
            normalized_rows.append(
                {
                    "entity": entity,
                    "observed_at": observed_at,
                    "value": value,
                    "source": source,
                    "source_row": processed,
                }
            )
            if abs(zscore) >= config.zscore_threshold and len(previous_values) >= 2:
                state.anomaly_count += 1
                state.anomaly_score = max(state.anomaly_score, abs(zscore))
                anomaly_rows.append(
                    {
                        "entity": entity,
                        "observed_at": observed_at,
                        "value": value,
                        "zscore": round(zscore, 6),
                        "baseline_mean": round(mean or 0.0, 6),
                        "baseline_stddev": round(stddev or 0.0, 6),
                        "source": source,
                        "issue": "rolling_zscore_anomaly",
                    }
                )
            if run_id is not None and node_key and processed % config.progress_every_rows == 0:
                _events.emit_node_progress_isolated(
                    run_id=run_id,
                    node_key=node_key,
                    phase="analyzing",
                    phase_label="Analyzing stream",
                    message=f"Processed {processed:,} rows across {len(states):,} entities",
                    counts={
                        "processed_rows": processed,
                        "skipped_rows": skipped,
                        "entity_count": len(states),
                        "anomaly_count": len(anomaly_rows),
                    },
                )
    if processed == 0:
        raise ManagedPipelineValidationError("stream analytics found no numeric rows to analyze")
    signal_rows = _signal_rows(states, config)
    surveillance_rows = _surveillance_rows(states, config)
    risk_feed_rows = _risk_feed_rows(signal_rows, config)
    divergence_feed_rows = _divergence_feed_rows(signal_rows, config)
    telemetry_rows = [
        {
            "metric": "processed_rows",
            "value": processed,
            "detail": "Rows with a valid numeric signal value.",
        },
        {
            "metric": "skipped_rows",
            "value": skipped,
            "detail": "Rows skipped because required fields were missing or invalid.",
        },
        {
            "metric": "entity_count",
            "value": len(states),
            "detail": "Distinct entities observed in the stream.",
        },
        {
            "metric": "anomaly_count",
            "value": len(anomaly_rows),
            "detail": "Rows breaching the rolling z-score threshold.",
        },
        {
            "metric": "window",
            "value": config.window_seconds or config.window_size,
            "detail": (
                f"{config.window_seconds}-second rolling time window."
                if config.window_seconds
                else f"{config.window_size}-row rolling window."
            ),
        },
    ]
    return StreamAnalyticsResult(
        normalized_rows=normalized_rows,
        signal_rows=signal_rows,
        anomaly_rows=anomaly_rows,
        telemetry_rows=telemetry_rows,
        surveillance_rows=surveillance_rows,
        risk_feed_rows=risk_feed_rows,
        divergence_feed_rows=divergence_feed_rows,
        processed_rows=processed,
        skipped_rows=skipped,
        entity_count=len(states),
        source_count=source_count,
    )


def _stream_config(config: dict[str, Any]) -> StreamAnalyticsConfig:
    return StreamAnalyticsConfig(
        entity_column=_optional_string(config.get("entity_column")),
        time_column=_optional_string(config.get("time_column")),
        value_column=_optional_string(config.get("value_column")),
        window_size=_bounded_int(config.get("window_size"), default=128, minimum=2, maximum=10000),
        window_seconds=_bounded_optional_int(
            config.get("window_seconds"),
            minimum=1,
            maximum=86400,
        ),
        zscore_threshold=_bounded_float(config.get("zscore_threshold"), default=3.0, minimum=0.0),
        drift_threshold=_bounded_float(config.get("drift_threshold"), default=0.05, minimum=0.0),
        progress_every_rows=_bounded_int(
            config.get("progress_every_rows"),
            default=5000,
            minimum=100,
            maximum=1_000_000,
        ),
        include_risk_feed=bool(config.get("include_risk_feed") is True),
        risk_feed_limit=_bounded_int(
            config.get("risk_feed_limit"),
            default=25,
            minimum=1,
            maximum=_MAX_ENTITY_OUTPUTS,
        ),
        include_divergence_feed=bool(config.get("include_divergence_feed") is True),
        divergence_reference_entities=_string_tuple(config.get("divergence_reference_entities")),
        divergence_feed_limit=_bounded_int(
            config.get("divergence_feed_limit"),
            default=25,
            minimum=1,
            maximum=_MAX_ENTITY_OUTPUTS,
        ),
        include_surveillance_feed=bool(config.get("include_surveillance_feed") is True),
        expected_entities=_string_tuple(config.get("expected_entities")),
        stale_after_seconds=_bounded_int(
            config.get("stale_after_seconds"),
            default=300,
            minimum=1,
            maximum=86400,
        ),
        quiet_period_seconds=_bounded_int(
            config.get("quiet_period_seconds"),
            default=60,
            minimum=1,
            maximum=86400,
        ),
        duplicate_key_columns=_string_tuple(config.get("duplicate_key_columns")),
    )


__all__ = [
    "StreamAnalyticsConfig",
    "analyze_stream_assets",
    "dispatch_stream_analytics_node",
]
