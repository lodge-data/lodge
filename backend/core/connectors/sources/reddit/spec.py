"""Config spec for the Reddit source."""

from __future__ import annotations

from backend.core.connectors.sources.reddit.config import (
    _AVAILABLE_SORTS,
    _AVAILABLE_TOP_WINDOWS,
    _DEFAULT_MAX_POSTS_PER_SUBREDDIT,
    _DEFAULT_OUTPUT_TABLE_NAME,
    _DEFAULT_TIMEOUT_SECONDS,
    _DEFAULT_USER_AGENT,
    _MAX_MAX_POSTS_PER_SUBREDDIT,
    _MAX_TIMEOUT_SECONDS,
    _MIN_MAX_POSTS_PER_SUBREDDIT,
    _MIN_TIMEOUT_SECONDS,
)
from backend.core.connectors.sources.spec import SECRET_MARKER, ConfigSpec


def reddit_config_spec(connector_type: str) -> ConfigSpec:
    return ConfigSpec(
        connector_type=connector_type,
        display_name="Reddit",
        documentation_url="https://www.reddit.com/dev/api/",
        config_schema={
            "type": "object",
            "required": ["subreddits"],
            "properties": {
                "subreddits": {
                    "type": "array",
                    "items": {"type": "string"},
                    "title": "Subreddit names",
                    "description": (
                        "Subreddit names without the r/ prefix "
                        "(e.g. 'programming', 'rust'). Max 20 per "
                        "connector to stay within Reddit's anonymous rate limit."
                    ),
                },
                "sort": {
                    "type": "string",
                    "enum": list(_AVAILABLE_SORTS),
                    "default": "hot",
                    "title": "Sort",
                },
                "top_window": {
                    "type": "string",
                    "enum": list(_AVAILABLE_TOP_WINDOWS),
                    "default": "day",
                    "title": "Top window (sort=top|controversial only)",
                },
                "max_posts_per_subreddit_per_sync": {
                    "type": "integer",
                    "default": _DEFAULT_MAX_POSTS_PER_SUBREDDIT,
                    "minimum": _MIN_MAX_POSTS_PER_SUBREDDIT,
                    "maximum": _MAX_MAX_POSTS_PER_SUBREDDIT,
                    "title": "Max posts per subreddit per sync",
                },
                "include_nsfw": {
                    "type": "boolean",
                    "default": False,
                    "title": "Include NSFW (over_18) posts",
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
                    "description": (
                        "Reddit blocks default UAs. Identifies your application + contact "
                        "for high-volume use."
                    ),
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
                    "title": "User OAuth token with submit scope (writes only)",
                    SECRET_MARKER: True,
                }
            },
        },
        features={
            "supports_check_connection": True,
            "supports_incremental": False,
            "default_state_mode": "internal",
            "trigger_modes": ["scheduled", "manual"],
            "default_sync_interval_minutes": 60,
            "minimum_sync_interval_minutes": 15,
            "rate_limit_notes": (
                "Reddit's anonymous tier limits a single IP to ~10 req/min. "
                "Each sync issues at most ceil(max_posts/100) requests per "
                "subreddit; default config (20 subs x 50 posts) is 20 requests. "
                "Keep sync interval >= 15 min."
            ),
        },
        handler_categories=[],
    )
