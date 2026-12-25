"""Config spec for the FRED source."""

from __future__ import annotations

from backend.core.connectors.sources.fred.config import (
    _DATE_PATTERN,
    _DEFAULT_OUTPUT_TABLE_NAME,
    _DEFAULT_TIMEOUT_SECONDS,
    _DEFAULT_USER_AGENT,
    _MAX_TIMEOUT_SECONDS,
    _MIN_TIMEOUT_SECONDS,
    _SERIES_ID_PATTERN,
)
from backend.core.connectors.sources.spec import SECRET_MARKER, ConfigSpec


def build_fred_spec(connector_type: str) -> ConfigSpec:
    return ConfigSpec(
        connector_type=connector_type,
        display_name="FRED (St. Louis Fed)",
        documentation_url="https://fred.stlouisfed.org/docs/api/fred/",
        config_schema={
            "type": "object",
            "required": ["series_ids"],
            "properties": {
                "series_ids": {
                    "type": "array",
                    "items": {"type": "string", "pattern": _SERIES_ID_PATTERN},
                    "title": "FRED series IDs",
                    "description": (
                        "FRED series identifiers (e.g. GDP, UNRATE, "
                        "CPIAUCSL). Alphanumeric + underscore; max 50 "
                        "per connector."
                    ),
                },
                "observation_start": {
                    "type": "string",
                    "pattern": _DATE_PATTERN,
                    "title": "Initial backfill start (YYYY-MM-DD)",
                    "description": (
                        "First sync only: ignore observations dated "
                        "earlier than this. Later syncs use the per-"
                        "series cursor and this is ignored."
                    ),
                },
                "output_table_name": {
                    "type": "string",
                    "default": _DEFAULT_OUTPUT_TABLE_NAME,
                    "title": "Output DataTable name",
                    "description": "Observations upsert by (series_id, date) on subsequent syncs.",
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
        credentials_schema={
            "type": "object",
            "required": ["api_key"],
            "properties": {
                "api_key": {
                    "type": "string",
                    "format": "password",
                    SECRET_MARKER: True,
                    "title": "FRED API key",
                    "description": "Free key from https://fred.stlouisfed.org/docs/api/api_key.html",
                },
            },
        },
        features={
            "supports_check_connection": True,
            "supports_incremental": True,
            "default_state_mode": "internal",
            "trigger_modes": ["scheduled", "manual"],
            "default_sync_interval_minutes": 360,
            "minimum_sync_interval_minutes": 60,
            "rate_limit_notes": (
                "FRED's published limit is 120 requests per 60 seconds. "
                "Each sync issues 2 requests per series (metadata + "
                "observations); default cap of 50 series stays under "
                "the per-minute limit."
            ),
        },
        handler_categories=[],
    )
