"""Config spec for the Hacker News source."""

from __future__ import annotations

from backend.core.connectors.sources.hackernews.config import (
    _AVAILABLE_STREAMS,
    _DEFAULT_MAX_ITEMS_PER_STREAM,
    _DEFAULT_OUTPUT_TABLE_NAME,
    _DEFAULT_STREAMS,
    _DEFAULT_TIMEOUT_SECONDS,
    _DEFAULT_USER_AGENT,
    _MAX_MAX_ITEMS_PER_STREAM,
    _MAX_TIMEOUT_SECONDS,
    _MIN_MAX_ITEMS_PER_STREAM,
    _MIN_TIMEOUT_SECONDS,
)
from backend.core.connectors.sources.spec import ConfigSpec


def build_hackernews_spec(connector_type: str) -> ConfigSpec:
    return ConfigSpec(
        connector_type=connector_type,
        display_name="Hacker News",
        documentation_url="https://docs.lodgelabs.ai/getting-started/connect-your-data",
        config_schema={
            "type": "object",
            "required": [],
            "properties": {
                "streams": {
                    "type": "array",
                    "items": {
                        "type": "string",
                        "enum": list(_AVAILABLE_STREAMS),
                    },
                    "default": list(_DEFAULT_STREAMS),
                    "title": "Ranking lists",
                    "description": (
                        "Which HN ranking endpoints to pull each sync. "
                        "All six map to /v0/<name>.json."
                    ),
                },
                "max_items_per_stream": {
                    "type": "integer",
                    "default": _DEFAULT_MAX_ITEMS_PER_STREAM,
                    "minimum": _MIN_MAX_ITEMS_PER_STREAM,
                    "maximum": _MAX_MAX_ITEMS_PER_STREAM,
                    "title": "Max items per stream per sync",
                    "description": (
                        "Cap on items fetched from each ranking list. HN "
                        "publishes up to 500 IDs per list; the default of 30 "
                        "mirrors the front-page view."
                    ),
                },
                "output_table_name": {
                    "type": "string",
                    "default": _DEFAULT_OUTPUT_TABLE_NAME,
                    "title": "Output DataTable name",
                    "description": (
                        "Display name for the DataTable this connector "
                        "materializes. Items upsert by (stream, item_id) on "
                        "subsequent syncs."
                    ),
                },
                "user_agent": {
                    "type": "string",
                    "default": _DEFAULT_USER_AGENT,
                    "title": "HTTP User-Agent",
                },
                "request_timeout_seconds": {
                    "type": "integer",
                    "default": _DEFAULT_TIMEOUT_SECONDS,
                    "minimum": _MIN_TIMEOUT_SECONDS,
                    "maximum": _MAX_TIMEOUT_SECONDS,
                    "title": "Per-request timeout (seconds)",
                },
            },
        },
        credentials_schema={"type": "object", "properties": {}},
        features={
            "supports_check_connection": True,
            "supports_incremental": False,
            "default_state_mode": "internal",
            "trigger_modes": ["scheduled", "manual"],
            "default_sync_interval_minutes": 30,
            "minimum_sync_interval_minutes": 5,
            "rate_limit_notes": (
                "HN's Firebase API has no published rate limit but each sync "
                "issues ~1 + max_items_per_stream requests per configured "
                "stream. Default config (6 streams x 30 items) is ~186 "
                "requests per sync."
            ),
        },
        handler_categories=[],
    )
