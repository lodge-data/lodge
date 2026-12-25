"""Configuration helpers for the Hacker News source."""

from __future__ import annotations

from typing import Any

_HN_BASE = "https://hacker-news.firebaseio.com/v0"
_DEFAULT_USER_AGENT = "Mozilla/5.0 (compatible; LodgeHNBot/1.0; +https://joinlodge.com)"
_DEFAULT_OUTPUT_TABLE_NAME = "hackernews_items"
_DEFAULT_TIMEOUT_SECONDS = 30
_MIN_TIMEOUT_SECONDS = 5
_MAX_TIMEOUT_SECONDS = 120
_DEFAULT_MAX_ITEMS_PER_STREAM = 30
_MIN_MAX_ITEMS_PER_STREAM = 1
_MAX_MAX_ITEMS_PER_STREAM = 500
_ITEM_FETCH_CONCURRENCY = 10

_AVAILABLE_STREAMS: tuple[str, ...] = (
    "topstories",
    "newstories",
    "beststories",
    "askstories",
    "showstories",
    "jobstories",
)
_DEFAULT_STREAMS: tuple[str, ...] = _AVAILABLE_STREAMS


class HackerNewsConfigError(ValueError):
    """Operator-supplied config is missing required fields or has a bad shape."""


def _coerce_stream_list(value: Any) -> list[str]:
    if value is None:
        return list(_DEFAULT_STREAMS)
    if not isinstance(value, list) or not value:
        raise HackerNewsConfigError("config.streams must be a non-empty list of stream names.")
    cleaned: list[str] = []
    for entry in value:
        if not isinstance(entry, str):
            raise HackerNewsConfigError(f"config.streams contains non-string entry: {entry!r}")
        normalized = entry.strip().lower()
        if normalized not in _AVAILABLE_STREAMS:
            raise HackerNewsConfigError(
                f"config.streams entry {entry!r} is not one of {list(_AVAILABLE_STREAMS)}."
            )
        if normalized not in cleaned:
            cleaned.append(normalized)
    return cleaned
