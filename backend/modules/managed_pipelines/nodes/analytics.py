"""Analytics managed-pipeline node definitions."""

from __future__ import annotations

from backend.models.pipelines import ManagedPipelineNodeType
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.nodes.constants import (
    COMMON_UPSTREAM_OPTIONAL,
    NODE_PROGRESS_EVENT,
    PRIMITIVE_ASSET_BUNDLE,
)
from backend.modules.managed_pipelines.nodes.types import (
    PipelineNodeDefinition,
    PipelineNodePort,
)

ANALYTICS_NODE_DEFINITIONS: tuple[PipelineNodeDefinition, ...] = (
    PipelineNodeDefinition(
        key="analytics:stream-frontier",
        node_type=ManagedPipelineNodeType.STREAM_ANALYTICS.value,
        category="analytics",
        label="Live stream analytics",
        description=(
            "Compute rolling anomaly, drift, volatility, and drawdown signals from "
            "high-volume event or time-series inputs."
        ),
        icon="activity",
        color="rose",
        draft_config_schema={
            "type": "object",
            "properties": {
                "static_input_assets": {
                    "type": "array",
                    "title": "Input assets",
                    "items": {"type": "object"},
                },
                "entity_column": {
                    "type": "string",
                    "title": "Entity column",
                    "description": (
                        "Identifier column such as symbol, ticker, account, or entity."
                    ),
                },
                "time_column": {
                    "type": "string",
                    "title": "Time column",
                    "description": "Timestamp/date column. Auto-detected when omitted.",
                },
                "value_column": {
                    "type": "string",
                    "title": "Value column",
                    "description": (
                        "Numeric signal column such as price, amount, score, or close."
                    ),
                },
                "window_size": {
                    "type": "integer",
                    "minimum": 2,
                    "maximum": 10000,
                    "default": 128,
                },
                "window_seconds": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 86400,
                    "description": "Optional time-based rolling window in seconds.",
                },
                "zscore_threshold": {"type": "number", "minimum": 0, "default": 3},
                "drift_threshold": {
                    "type": "number",
                    "minimum": 0,
                    "default": 0.05,
                },
                "progress_every_rows": {
                    "type": "integer",
                    "minimum": 100,
                    "maximum": 1000000,
                    "default": 5000,
                },
                "include_risk_feed": {
                    "type": "boolean",
                    "default": False,
                    "description": "Emit a concise ranked table of latest risk changes.",
                },
                "risk_feed_limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 1000,
                    "default": 25,
                },
                "include_divergence_feed": {
                    "type": "boolean",
                    "default": False,
                    "description": (
                        "Emit a table comparing each entity's movement against "
                        "configured reference entities."
                    ),
                },
                "divergence_reference_entities": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Entities to use as the movement baseline.",
                },
                "divergence_feed_limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 1000,
                    "default": 25,
                },
                "include_surveillance_feed": {
                    "type": "boolean",
                    "default": False,
                    "description": (
                        "Emit source-health checks for stale feeds, missing symbols, "
                        "duplicates, sudden jumps, and quiet periods."
                    ),
                },
                "expected_entities": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Entities that must appear in the stream.",
                },
                "stale_after_seconds": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 86400,
                    "default": 300,
                },
                "quiet_period_seconds": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 86400,
                    "default": 60,
                },
                "duplicate_key_columns": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Optional row columns that define duplicate stream events."
                    ),
                },
            },
        },
        optional_config=frozenset(
            {
                "static_input_assets",
                "entity_column",
                "time_column",
                "value_column",
                "window_size",
                "window_seconds",
                "zscore_threshold",
                "drift_threshold",
                "progress_every_rows",
                "include_risk_feed",
                "risk_feed_limit",
                "include_divergence_feed",
                "divergence_reference_entities",
                "divergence_feed_limit",
                "include_surveillance_feed",
                "expected_entities",
                "stale_after_seconds",
                "quiet_period_seconds",
                "duplicate_key_columns",
            }
        )
        | COMMON_UPSTREAM_OPTIONAL,
        input_ports=(
            PipelineNodePort(
                key="events",
                label="Event stream",
                asset_kind=AssetKind.DATATABLE.value,
                direction="input",
                cardinality="many",
                required=False,
            ),
        ),
        output_ports=(
            PipelineNodePort(
                key="signals",
                label="Analytics signals",
                asset_kind=PRIMITIVE_ASSET_BUNDLE,
                direction="output",
                cardinality="many",
            ),
        ),
        emitted_events=("stream_analytics.signals",),
        progress_events=(NODE_PROGRESS_EVENT,),
        materialized_asset_kinds=(AssetKind.DATATABLE.value,),
        runtime_handler="stream_analytics",
    ),
)

__all__ = ["ANALYTICS_NODE_DEFINITIONS"]
