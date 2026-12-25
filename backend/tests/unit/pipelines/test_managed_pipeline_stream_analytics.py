from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.stream_analytics_runtime import (
    StreamAnalyticsConfig,
    _datatable_output,
    _hydrate_asset_rows,
    analyze_stream_assets,
)


def test_stream_analytics_flags_breakout_and_ranks_entity_signals() -> None:
    result = analyze_stream_assets(
        [
            {
                "asset_kind": "datatable",
                "display_name": "market ticks",
                "columns": ["symbol", "observed_at", "price"],
                "rows": [
                    {"symbol": "BTC", "observed_at": "2026-06-18T16:00:00Z", "price": 100},
                    {"symbol": "BTC", "observed_at": "2026-06-18T16:00:01Z", "price": 101},
                    {"symbol": "BTC", "observed_at": "2026-06-18T16:00:02Z", "price": 99},
                    {"symbol": "BTC", "observed_at": "2026-06-18T16:00:03Z", "price": 250},
                    {"symbol": "SOL", "observed_at": "2026-06-18T16:00:00Z", "price": 10},
                    {"symbol": "SOL", "observed_at": "2026-06-18T16:00:01Z", "price": 10.2},
                ],
            }
        ],
        config=StreamAnalyticsConfig(window_size=16, zscore_threshold=3, drift_threshold=0.2),
    )

    assert result.processed_rows == 6
    assert result.skipped_rows == 0
    assert result.entity_count == 2
    assert len(result.normalized_rows) == 6
    assert result.normalized_rows[0] == {
        "entity": "BTC",
        "observed_at": "2026-06-18T16:00:00Z",
        "value": 100.0,
        "source": "market ticks",
        "source_row": 1,
    }
    assert result.signal_rows[0]["entity"] == "BTC"
    assert result.signal_rows[0]["signal"] == "statistical_breakout"
    assert result.signal_rows[0]["anomaly_count"] == 1
    assert result.anomaly_rows == [
        {
            "entity": "BTC",
            "observed_at": "2026-06-18T16:00:03Z",
            "value": 250.0,
            "zscore": 150.0,
            "baseline_mean": 100.0,
            "baseline_stddev": 1.0,
            "source": "market ticks",
            "issue": "rolling_zscore_anomaly",
        }
    ]


def test_stream_analytics_keeps_empty_anomaly_output_semantically_valid() -> None:
    result = analyze_stream_assets(
        [
            {
                "asset_kind": "datatable",
                "display_name": "stable telemetry",
                "columns": ["entity", "timestamp", "value"],
                "rows": [
                    {"entity": "queue_depth", "timestamp": "1", "value": 100},
                    {"entity": "queue_depth", "timestamp": "2", "value": 101},
                    {"entity": "queue_depth", "timestamp": "3", "value": 100},
                ],
            }
        ],
        config=StreamAnalyticsConfig(window_size=8, zscore_threshold=10, drift_threshold=10),
    )

    assert result.anomaly_rows == []
    assert next(row for row in result.telemetry_rows if row["metric"] == "anomaly_count") == {
        "metric": "anomaly_count",
        "value": 0,
        "detail": "Rows breaching the rolling z-score threshold.",
    }


def test_stream_analytics_uses_time_based_window_when_configured() -> None:
    result = analyze_stream_assets(
        [
            {
                "asset_kind": "datatable",
                "display_name": "market ticks",
                "columns": ["symbol", "observed_at", "price"],
                "rows": [
                    {"symbol": "BTC", "observed_at": "2026-06-18T16:00:00Z", "price": 100},
                    {"symbol": "BTC", "observed_at": "2026-06-18T16:00:30Z", "price": 102},
                    {"symbol": "BTC", "observed_at": "2026-06-18T16:02:00Z", "price": 120},
                ],
            }
        ],
        config=StreamAnalyticsConfig(
            entity_column="symbol",
            time_column="observed_at",
            value_column="price",
            window_seconds=60,
            zscore_threshold=1,
        ),
    )

    signal = result.signal_rows[0]
    assert signal["rows_seen"] == 3
    assert signal["rolling_mean"] == 120
    assert signal["rolling_stddev"] == 0
    assert next(row for row in result.telemetry_rows if row["metric"] == "window") == {
        "metric": "window",
        "value": 60,
        "detail": "60-second rolling time window.",
    }


def test_stream_analytics_emits_concise_risk_feed_when_enabled() -> None:
    result = analyze_stream_assets(
        [
            {
                "asset_kind": "datatable",
                "display_name": "GLP-1 market ticks",
                "columns": ["symbol", "observed_at", "price"],
                "rows": [
                    {"symbol": "NVO", "observed_at": "2026-06-18T16:00:00Z", "price": 100},
                    {"symbol": "NVO", "observed_at": "2026-06-18T16:00:10Z", "price": 99},
                    {"symbol": "NVO", "observed_at": "2026-06-18T16:00:20Z", "price": 92},
                    {"symbol": "LLY", "observed_at": "2026-06-18T16:00:00Z", "price": 200},
                    {"symbol": "LLY", "observed_at": "2026-06-18T16:00:10Z", "price": 201},
                ],
            }
        ],
        config=StreamAnalyticsConfig(
            entity_column="symbol",
            time_column="observed_at",
            value_column="price",
            window_size=8,
            zscore_threshold=100,
            drift_threshold=0.03,
            include_risk_feed=True,
            risk_feed_limit=2,
        ),
    )

    assert [row["entity"] for row in result.risk_feed_rows] == ["NVO", "LLY"]
    assert result.risk_feed_rows[0]["signal"] == "drawdown_regime"
    assert result.risk_feed_rows[0]["what_changed"] == (
        "Latest price is below the recent peak by the configured threshold."
    )


def test_stream_analytics_emits_divergence_feed_for_mixed_market_inputs() -> None:
    result = analyze_stream_assets(
        [
            {
                "asset_kind": "datatable",
                "display_name": "Coinbase live ticks",
                "columns": ["product_id", "event_time", "price"],
                "rows": [
                    {
                        "product_id": "BTC-USD",
                        "event_time": "2026-06-18T16:00:00Z",
                        "price": 100,
                    },
                    {
                        "product_id": "BTC-USD",
                        "event_time": "2026-06-18T16:00:30Z",
                        "price": 108,
                    },
                    {
                        "product_id": "SOL-USD",
                        "event_time": "2026-06-18T16:00:00Z",
                        "price": 50,
                    },
                    {
                        "product_id": "SOL-USD",
                        "event_time": "2026-06-18T16:00:30Z",
                        "price": 49,
                    },
                ],
            },
            {
                "asset_kind": "datatable",
                "display_name": "Yahoo Finance PLTR quotes",
                "columns": ["symbol", "observed_at", "price"],
                "rows": [
                    {"symbol": "PLTR", "observed_at": "2026-06-18T16:00:00Z", "price": 200},
                    {"symbol": "PLTR", "observed_at": "2026-06-18T16:00:30Z", "price": 202},
                ],
            },
        ],
        config=StreamAnalyticsConfig(
            entity_column="symbol",
            time_column="observed_at",
            value_column="price",
            window_size=8,
            zscore_threshold=100,
            drift_threshold=0.03,
            include_divergence_feed=True,
            divergence_reference_entities=("PLTR",),
            divergence_feed_limit=5,
        ),
    )

    assert [row["entity"] for row in result.divergence_feed_rows] == [
        "BTC-USD",
        "SOL-USD",
    ]
    assert result.divergence_feed_rows[0]["reference_entity"] == "PLTR"
    assert result.divergence_feed_rows[0]["signal"] == "meaningful_divergence"
    assert result.divergence_feed_rows[0]["divergence"] == 0.07


def test_stream_analytics_emits_surveillance_checks_when_enabled() -> None:
    result = analyze_stream_assets(
        [
            {
                "asset_kind": "datatable",
                "display_name": "Coinbase live ticks",
                "columns": ["product_id", "event_time", "price"],
                "rows": [
                    {
                        "product_id": "BTC-USD",
                        "event_time": "2026-06-18T16:00:00Z",
                        "price": 100,
                    },
                    {
                        "product_id": "BTC-USD",
                        "event_time": "2026-06-18T16:00:01Z",
                        "price": 101,
                    },
                    {
                        "product_id": "BTC-USD",
                        "event_time": "2026-06-18T16:00:01Z",
                        "price": 101,
                    },
                    {
                        "product_id": "BTC-USD",
                        "event_time": "2026-06-18T16:00:02Z",
                        "price": 250,
                    },
                    {
                        "product_id": "SOL-USD",
                        "event_time": "2026-06-18T16:00:00Z",
                        "price": 50,
                    },
                    {
                        "product_id": "SOL-USD",
                        "event_time": "2026-06-18T16:02:30Z",
                        "price": 50.1,
                    },
                ],
            }
        ],
        config=StreamAnalyticsConfig(
            entity_column="product_id",
            time_column="event_time",
            value_column="price",
            window_size=16,
            zscore_threshold=3,
            include_surveillance_feed=True,
            expected_entities=("BTC-USD", "SOL-USD", "HYPE-USD"),
            quiet_period_seconds=60,
            stale_after_seconds=60,
        ),
    )

    issues = {(row["entity"], row["issue_type"]): row for row in result.surveillance_rows}
    assert issues[("HYPE-USD", "missing_symbol")]["severity"] == "critical"
    assert issues[("BTC-USD", "stale_feed")]["severity"] == "warning"
    assert issues[("BTC-USD", "duplicate_rows")]["severity"] == "warning"
    assert issues[("BTC-USD", "sudden_jump")]["severity"] == "warning"
    assert issues[("SOL-USD", "quiet_period")]["severity"] == "warning"


def test_stream_analytics_skips_non_numeric_health_tables() -> None:
    result = analyze_stream_assets(
        [
            {
                "asset_kind": "datatable",
                "display_name": "Coinbase ticker",
                "columns": ["product_id", "event_time", "price"],
                "rows": [
                    {
                        "product_id": "BTC-USD",
                        "event_time": "2026-06-18T16:00:00Z",
                        "price": 100,
                    },
                    {
                        "product_id": "BTC-USD",
                        "event_time": "2026-06-18T16:00:10Z",
                        "price": 101,
                    },
                ],
            },
            {
                "asset_kind": "datatable",
                "display_name": "Coinbase heartbeats",
                "columns": ["event_time", "sequence"],
                "rows": [
                    {"event_time": "2026-06-18T16:00:00Z", "sequence": "1"},
                    {"event_time": "2026-06-18T16:00:10Z", "sequence": "2"},
                ],
            },
        ],
        config=StreamAnalyticsConfig(
            entity_column="product_id",
            time_column="event_time",
            value_column="price",
            window_size=8,
        ),
    )

    assert result.processed_rows == 2
    assert result.skipped_rows == 2
    assert [row["entity"] for row in result.signal_rows] == ["BTC-USD"]


def test_stream_analytics_hydrates_ephemeral_preview_rows() -> None:
    hydrated = _hydrate_asset_rows(
        None,
        None,
        {
            "asset_kind": "datatable",
            "asset_id": None,
            "display_name": "Yahoo Finance live preview",
            "preview_columns": ["symbol", "observed_at", "price"],
            "preview_rows": [
                {"symbol": "NVO", "observed_at": "2026-06-19T02:37:56Z", "price": 43.19}
            ],
            "row_count": 1,
            "test_run": True,
            "materialized": False,
        },
    )

    result = analyze_stream_assets(
        [hydrated],
        config=StreamAnalyticsConfig(
            entity_column="symbol",
            time_column="observed_at",
            value_column="price",
            window_size=8,
        ),
    )

    assert hydrated["rows"] == [
        {"symbol": "NVO", "observed_at": "2026-06-19T02:37:56Z", "price": 43.19}
    ]
    assert hydrated["read_source"] == "preview_rows"
    assert result.processed_rows == 1
    assert result.normalized_rows == [
        {
            "entity": "NVO",
            "observed_at": "2026-06-19T02:37:56Z",
            "value": 43.19,
            "source": "Yahoo Finance live preview",
            "source_row": 1,
        }
    ]
    assert result.signal_rows[0]["entity"] == "NVO"


def test_stream_analytics_output_identity_is_scoped_to_definition_node(
    db_session: Session,
    project: Project,
) -> None:
    first_node_id = uuid.uuid4()
    second_node_id = uuid.uuid4()
    first = ExecutionNode(
        node_key="market_stream_analytics",
        node_type="stream_analytics",
        config={},
        dependencies=[],
        enabled=True,
        node_id=str(first_node_id),
        definition_id=str(uuid.uuid4()),
    )
    second = ExecutionNode(
        node_key="market_stream_analytics",
        node_type="stream_analytics",
        config={},
        dependencies=[],
        enabled=True,
        node_id=str(second_node_id),
        definition_id=str(uuid.uuid4()),
    )

    first_output = _datatable_output(
        db_session,
        project,
        first,
        "stream_signals",
        "Stream analytics signals",
        [{"entity": "BTC", "rows_seen": 1}],
    )
    rerun_output = _datatable_output(
        db_session,
        project,
        first,
        "stream_signals",
        "Stream analytics signals",
        [{"entity": "BTC", "rows_seen": 2}],
    )
    second_output = _datatable_output(
        db_session,
        project,
        second,
        "stream_signals",
        "Stream analytics signals",
        [{"entity": "SOL", "rows_seen": 1}],
    )

    assert rerun_output["asset_id"] == first_output["asset_id"]
    assert second_output["asset_id"] != first_output["asset_id"]


def test_materialized_stream_analytics_output_keeps_rows_in_table_not_run_metadata(
    db_session: Session,
    project: Project,
) -> None:
    node = ExecutionNode(
        node_key="market_stream_analytics",
        node_type="stream_analytics",
        config={},
        dependencies=[],
        enabled=True,
        node_id=str(uuid.uuid4()),
        definition_id=str(uuid.uuid4()),
    )

    output = _datatable_output(
        db_session,
        project,
        node,
        "stream_signals",
        "Stream analytics signals",
        [{"entity": f"SYMBOL-{index}", "rows_seen": index} for index in range(500)],
    )

    assert output["materialized"] is True
    assert output["asset_id"]
    assert output["row_count"] == 500
    assert output["preview_columns"] == ["entity", "rows_seen"]
    assert "rows" not in output
    assert "preview_rows" not in output
