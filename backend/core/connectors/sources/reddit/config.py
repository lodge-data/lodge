"""Configuration helpers for the Reddit source."""

from __future__ import annotations

from typing import Any

_REDDIT_BASE = "https://www.reddit.com"
_DEFAULT_USER_AGENT = "Mozilla/5.0 (compatible; LodgeRedditBot/1.0; +https://joinlodge.com)"
_DEFAULT_OUTPUT_TABLE_NAME = "reddit_posts"
_DEFAULT_TIMEOUT_SECONDS = 30
_MIN_TIMEOUT_SECONDS = 5
_MAX_TIMEOUT_SECONDS = 120
_DEFAULT_MAX_POSTS_PER_SUBREDDIT = 50
_MIN_MAX_POSTS_PER_SUBREDDIT = 1
_MAX_MAX_POSTS_PER_SUBREDDIT = 1000
_PAGE_LIMIT = 100  # Reddit's max per page
_MAX_SUBREDDITS_PER_SOURCE = 20

_AVAILABLE_SORTS: tuple[str, ...] = (
    "hot",
    "new",
    "top",
    "rising",
    "controversial",
)
_AVAILABLE_TOP_WINDOWS: tuple[str, ...] = ("hour", "day", "week", "month", "year", "all")


class RedditConfigError(ValueError):
    """Operator-supplied config is missing required fields or has a bad shape."""


def _is_valid_subreddit(name: str) -> bool:
    """Reddit names: 3-21 alphanumeric + underscore, can't start with digit."""

    if not 3 <= len(name) <= 21:
        return False
    if not name[0].isalpha() and name[0] != "_":
        return False
    return all(c.isalnum() or c == "_" for c in name)


def _coerce_subreddits(value: Any) -> list[str]:
    if not isinstance(value, list) or not value:
        raise RedditConfigError("config.subreddits must be a non-empty list of subreddit names.")
    cleaned: list[str] = []
    for entry in value:
        if not isinstance(entry, str):
            raise RedditConfigError(f"config.subreddits contains non-string entry: {entry!r}")
        stripped = entry.strip()
        for prefix in ("/r/", "r/", "/"):
            if stripped.startswith(prefix):
                stripped = stripped[len(prefix) :]
                break
        if not stripped:
            continue
        if not _is_valid_subreddit(stripped):
            raise RedditConfigError(
                f"config.subreddits entry {entry!r} is not a valid subreddit "
                "name (3-21 alphanumeric/underscore, must start with letter)."
            )
        if stripped not in cleaned:
            cleaned.append(stripped)
    if not cleaned:
        raise RedditConfigError("config.subreddits must contain at least one name.")
    if len(cleaned) > _MAX_SUBREDDITS_PER_SOURCE:
        raise RedditConfigError(
            f"config.subreddits has {len(cleaned)} entries; max "
            f"{_MAX_SUBREDDITS_PER_SOURCE} per connector (anonymous rate "
            "limit is ~10 req/min)."
        )
    return cleaned


def _coerce_sort(value: Any) -> str:
    if value is None:
        return "hot"
    if not isinstance(value, str):
        raise RedditConfigError("config.sort must be a string.")
    normalized = value.strip().lower()
    if normalized not in _AVAILABLE_SORTS:
        raise RedditConfigError(f"config.sort {value!r} must be one of {list(_AVAILABLE_SORTS)}.")
    return normalized


def _coerce_top_window(value: Any) -> str:
    if value is None:
        return "day"
    if not isinstance(value, str):
        raise RedditConfigError("config.top_window must be a string.")
    normalized = value.strip().lower()
    if normalized not in _AVAILABLE_TOP_WINDOWS:
        raise RedditConfigError(
            f"config.top_window {value!r} must be one of {list(_AVAILABLE_TOP_WINDOWS)}."
        )
    return normalized


def _coerce_bool(value: Any, *, field_name: str, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    raise RedditConfigError(f"config.{field_name} must be a boolean.")
