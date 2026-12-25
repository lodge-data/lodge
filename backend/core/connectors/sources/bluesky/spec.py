"""Config spec for the Bluesky source."""

from __future__ import annotations

from backend.core.connectors.sources.bluesky.config import (
    _DEFAULT_INITIAL_LOOKBACK_DAYS,
    _DEFAULT_MAX_POSTS_PER_HANDLE,
    _DEFAULT_OUTPUT_TABLE_NAME,
    _DEFAULT_TIMEOUT_SECONDS,
    _DEFAULT_USER_AGENT,
    _HANDLE_PATTERN,
    _MAX_INITIAL_LOOKBACK_DAYS,
    _MAX_MAX_POSTS_PER_HANDLE,
    _MAX_TIMEOUT_SECONDS,
    _MIN_INITIAL_LOOKBACK_DAYS,
    _MIN_MAX_POSTS_PER_HANDLE,
    _MIN_TIMEOUT_SECONDS,
)
from backend.core.connectors.sources.spec import SECRET_MARKER, ConfigSpec


def build_bluesky_spec(connector_type: str) -> ConfigSpec:
    return ConfigSpec(
        connector_type=connector_type,
        display_name="Bluesky",
        documentation_url="https://docs.bsky.app/docs/api/app-bsky-feed-get-author-feed",
        config_schema={
            "type": "object",
            "required": ["handles"],
            "properties": {
                "handles": {
                    "type": "array",
                    "items": {
                        "type": "string",
                        "pattern": _HANDLE_PATTERN,
                    },
                    "title": "Bluesky handles",
                    "description": (
                        "DNS-style handles (e.g. jay.bsky.team, "
                        "example.com). Max 50 per connector. "
                        "Leading @ is accepted and stripped."
                    ),
                },
                "max_posts_per_handle_per_sync": {
                    "type": "integer",
                    "default": _DEFAULT_MAX_POSTS_PER_HANDLE,
                    "minimum": _MIN_MAX_POSTS_PER_HANDLE,
                    "maximum": _MAX_MAX_POSTS_PER_HANDLE,
                    "title": "Max posts per handle per sync",
                },
                "initial_lookback_days": {
                    "type": "integer",
                    "default": _DEFAULT_INITIAL_LOOKBACK_DAYS,
                    "minimum": _MIN_INITIAL_LOOKBACK_DAYS,
                    "maximum": _MAX_INITIAL_LOOKBACK_DAYS,
                    "title": "Initial lookback window (days)",
                    "description": (
                        "On the FIRST sync for a handle, ignore posts "
                        "older than this. Later syncs use the per-handle cursor."
                    ),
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
        credentials_schema={
            "type": "object",
            "properties": {
                "publishing_token": {
                    "type": "string",
                    "title": "Bluesky hosted account access JWT (writes only)",
                    SECRET_MARKER: True,
                }
            },
        },
        features={
            "supports_check_connection": True,
            "supports_incremental": True,
            "default_state_mode": "internal",
            "trigger_modes": ["scheduled", "manual"],
            "default_sync_interval_minutes": 30,
            "minimum_sync_interval_minutes": 5,
            "rate_limit_notes": (
                "Bluesky's public AppView (public.api.bsky.app) is "
                "unauthenticated and rate-limited globally; one Lodge "
                "worker at default cadence (50 handles, 100 posts, every "
                "30 min) is well below the per-IP limit."
            ),
        },
        handler_categories=[],
    )
