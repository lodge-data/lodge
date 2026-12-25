"""Configuration helpers for the Bluesky source."""

from __future__ import annotations

from typing import Any

_BSKY_BASE = "https://public.api.bsky.app/xrpc"
_GET_AUTHOR_FEED = "app.bsky.feed.getAuthorFeed"
_DEFAULT_USER_AGENT = "Mozilla/5.0 (compatible; LodgeBlueskyBot/1.0; +https://joinlodge.com)"
_DEFAULT_OUTPUT_TABLE_NAME = "bluesky_posts"
_DEFAULT_TIMEOUT_SECONDS = 30
_MIN_TIMEOUT_SECONDS = 5
_MAX_TIMEOUT_SECONDS = 120
_DEFAULT_MAX_POSTS_PER_HANDLE = 100
_MIN_MAX_POSTS_PER_HANDLE = 1
_MAX_MAX_POSTS_PER_HANDLE = 1000
_DEFAULT_INITIAL_LOOKBACK_DAYS = 30
_MIN_INITIAL_LOOKBACK_DAYS = 1
_MAX_INITIAL_LOOKBACK_DAYS = 3650
_MAX_HANDLES_PER_SOURCE = 50
_PAGE_LIMIT = 100  # max permitted by Bluesky getAuthorFeed
_HANDLE_PATTERN = "^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$"


class BlueskyConfigError(ValueError):
    """Operator-supplied config is missing required fields or has a bad shape."""


def _is_valid_handle(value: str) -> bool:
    """Loose validation matching DNS-style Bluesky handles."""

    if not 3 <= len(value) <= 253:
        return False
    if value != value.lower():
        return False
    if not all(c.isalnum() or c in ".-" for c in value):
        return False
    if value.startswith(".") or value.endswith(".") or ".." in value:
        return False
    return "." in value


def _coerce_handles(value: Any) -> list[str]:
    if not isinstance(value, list) or not value:
        raise BlueskyConfigError("config.handles must be a non-empty list of Bluesky handles.")
    cleaned: list[str] = []
    for entry in value:
        if not isinstance(entry, str):
            raise BlueskyConfigError(f"config.handles contains non-string entry: {entry!r}")
        stripped = entry.strip().lower().lstrip("@")
        if not stripped:
            continue
        if not _is_valid_handle(stripped):
            raise BlueskyConfigError(
                f"config.handles entry {entry!r} is not a valid handle "
                "(DNS-style, lowercase, must contain a dot)."
            )
        if stripped not in cleaned:
            cleaned.append(stripped)
    if not cleaned:
        raise BlueskyConfigError("config.handles must contain at least one handle.")
    if len(cleaned) > _MAX_HANDLES_PER_SOURCE:
        raise BlueskyConfigError(
            f"config.handles contains {len(cleaned)} entries; max "
            f"{_MAX_HANDLES_PER_SOURCE} per connector."
        )
    return cleaned
