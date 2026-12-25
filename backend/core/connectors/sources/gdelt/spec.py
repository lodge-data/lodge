"""Config spec for the GDELT source."""

from __future__ import annotations

from backend.core.connectors.sources.gdelt.config import (
    _AVAILABLE_TIMESPANS,
    _DEFAULT_MAX_ARTICLES_PER_QUERY,
    _DEFAULT_OUTPUT_TABLE_NAME,
    _DEFAULT_TIMEOUT_SECONDS,
    _DEFAULT_USER_AGENT,
    _MAX_MAX_ARTICLES_PER_QUERY,
    _MAX_TIMEOUT_SECONDS,
    _MIN_MAX_ARTICLES_PER_QUERY,
    _MIN_TIMEOUT_SECONDS,
)
from backend.core.connectors.sources.spec import ConfigSpec


def build_gdelt_spec(connector_type: str) -> ConfigSpec:
    return ConfigSpec(
        connector_type=connector_type,
        display_name="GDELT",
        documentation_url="https://blog.gdeltproject.org/gdelt-doc-2-0-api-debuts/",
        config_schema={
            "type": "object",
            "required": ["queries"],
            "properties": {
                "queries": {
                    "type": "array",
                    "items": {"type": "string"},
                    "title": "GDELT DOC API queries",
                    "description": (
                        "List of GDELT DOC query strings. Each becomes a "
                        "separate stream and uses an independent cursor. Max "
                        "10 per connector."
                    ),
                },
                "timespan": {
                    "type": "string",
                    "enum": list(_AVAILABLE_TIMESPANS),
                    "default": "1d",
                    "title": "Lookback window",
                    "description": (
                        "How far back each request looks. Tighter windows "
                        "produce fewer rows but may miss articles between syncs."
                    ),
                },
                "max_articles_per_query_per_sync": {
                    "type": "integer",
                    "default": _DEFAULT_MAX_ARTICLES_PER_QUERY,
                    "minimum": _MIN_MAX_ARTICLES_PER_QUERY,
                    "maximum": _MAX_MAX_ARTICLES_PER_QUERY,
                    "title": "Max articles per query per sync",
                },
                "output_table_name": {
                    "type": "string",
                    "default": _DEFAULT_OUTPUT_TABLE_NAME,
                    "title": "Output DataTable name",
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
            "supports_incremental": True,
            "default_state_mode": "internal",
            "trigger_modes": ["scheduled", "manual"],
            "default_sync_interval_minutes": 60,
            "minimum_sync_interval_minutes": 15,
            "rate_limit_notes": (
                "GDELT DOC API limits a single IP to roughly 1 request per "
                "second. Each sync issues one request per configured query "
                "(max 10), so default config is well below the limit."
            ),
        },
        handler_categories=[],
    )
