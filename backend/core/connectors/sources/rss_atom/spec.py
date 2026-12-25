"""ConfigSpec construction for the RSS / Atom connector."""

from __future__ import annotations

from backend.core.connectors.sources.rss_atom.config import (
    _DEFAULT_INITIAL_LOOKBACK_DAYS,
    _DEFAULT_MAX_ENTRIES_PER_FEED,
    _DEFAULT_OUTPUT_TABLE_NAME,
    _DEFAULT_TIMEOUT_SECONDS,
    _DEFAULT_USER_AGENT,
    _MAX_INITIAL_LOOKBACK_DAYS,
    _MAX_MAX_ENTRIES_PER_FEED,
    _MAX_TIMEOUT_SECONDS,
    _MIN_INITIAL_LOOKBACK_DAYS,
    _MIN_MAX_ENTRIES_PER_FEED,
    _MIN_TIMEOUT_SECONDS,
)
from backend.core.connectors.sources.spec import ConfigSpec


def rss_atom_config_spec(connector_type: str) -> ConfigSpec:
    return ConfigSpec(
        connector_type=connector_type,
        display_name="RSS / Atom",
        documentation_url=("https://docs.lodgelabs.ai/getting-started/connect-your-data"),
        config_schema={
            "type": "object",
            "required": ["seed_mode"],
            "properties": {
                "seed_mode": {
                    "type": "string",
                    "enum": ["list", "datatable"],
                    "default": "list",
                    "title": "Feed source",
                    "description": (
                        "Where the feed URL list comes from each sync. "
                        "'list' uses the static URL list below; "
                        "'datatable' reads a column from an existing "
                        "Lodge DataTable in this project."
                    ),
                },
                "feed_urls": {
                    "type": "array",
                    "items": {"type": "string"},
                    "title": "Feed URLs",
                    "description": (
                        "Required when seed_mode='list'. Each entry must "
                        "start with http:// or https://."
                    ),
                },
                "seed_datatable_id": {
                    "type": "string",
                    "title": "Seed DataTable ID",
                    "description": (
                        "Required when seed_mode='datatable'. UUID of an "
                        "existing Lodge DataTable in the same project."
                    ),
                },
                "seed_url_column": {
                    "type": "string",
                    "title": "Seed URL column",
                    "description": (
                        "Required when seed_mode='datatable'. Column in "
                        "the seed DataTable holding feed URLs."
                    ),
                },
                "output_table_name": {
                    "type": "string",
                    "default": _DEFAULT_OUTPUT_TABLE_NAME,
                    "title": "Output DataTable name",
                    "description": (
                        "Display name for the DataTable this connector "
                        "materializes. Entries upsert by (feed_url, "
                        "entry_id) on subsequent syncs."
                    ),
                },
                "user_agent": {
                    "type": "string",
                    "default": _DEFAULT_USER_AGENT,
                    "title": "HTTP User-Agent",
                    "description": (
                        "Override when a feed host blocks the default "
                        "UA. Pretending to be a major browser is "
                        "discouraged; identifying as a feed reader is "
                        "the polite default."
                    ),
                },
                "request_timeout_seconds": {
                    "type": "integer",
                    "default": _DEFAULT_TIMEOUT_SECONDS,
                    "minimum": _MIN_TIMEOUT_SECONDS,
                    "maximum": _MAX_TIMEOUT_SECONDS,
                    "title": "Per-feed timeout (seconds)",
                },
                "max_entries_per_feed_per_sync": {
                    "type": "integer",
                    "default": _DEFAULT_MAX_ENTRIES_PER_FEED,
                    "minimum": _MIN_MAX_ENTRIES_PER_FEED,
                    "maximum": _MAX_MAX_ENTRIES_PER_FEED,
                    "title": "Max entries per feed per sync",
                    "description": (
                        "Cap on entries pulled from a single feed in one "
                        "sync. Big archives (Wikipedia recent changes, "
                        "Reddit /new RSS) can return thousands of "
                        "entries per fetch."
                    ),
                },
                "initial_lookback_days": {
                    "type": "integer",
                    "default": _DEFAULT_INITIAL_LOOKBACK_DAYS,
                    "minimum": _MIN_INITIAL_LOOKBACK_DAYS,
                    "maximum": _MAX_INITIAL_LOOKBACK_DAYS,
                    "title": "Initial lookback window (days)",
                    "description": (
                        "On the FIRST sync for a given feed, ignore "
                        "entries published earlier than this. Subsequent "
                        "syncs use the per-feed cursor instead."
                    ),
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
                "Each sync re-fetches every feed (no conditional GETs in "
                "v1). Pick a sync interval of 60 minutes or more for "
                "polite behavior on shared hosts; tighter intervals are "
                "fine for self-hosted feeds you control."
            ),
        },
        handler_categories=[],
    )
