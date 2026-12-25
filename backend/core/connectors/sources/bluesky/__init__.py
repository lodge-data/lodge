"""Bluesky (AT Protocol) connector source.

Compatibility facade for the Bluesky implementation. Importing this module
preserves the ``SourceRegistry`` side effect and the helper symbols used by
existing tests and callers.
"""

from __future__ import annotations

from backend.core.connectors.sources.bluesky.config import (
    _BSKY_BASE,
    _DEFAULT_INITIAL_LOOKBACK_DAYS,
    _DEFAULT_MAX_POSTS_PER_HANDLE,
    _DEFAULT_OUTPUT_TABLE_NAME,
    _DEFAULT_TIMEOUT_SECONDS,
    _DEFAULT_USER_AGENT,
    _GET_AUTHOR_FEED,
    _HANDLE_PATTERN,
    _MAX_HANDLES_PER_SOURCE,
    _MAX_INITIAL_LOOKBACK_DAYS,
    _MAX_MAX_POSTS_PER_HANDLE,
    _MAX_TIMEOUT_SECONDS,
    _MIN_INITIAL_LOOKBACK_DAYS,
    _MIN_MAX_POSTS_PER_HANDLE,
    _MIN_TIMEOUT_SECONDS,
    _PAGE_LIMIT,
    BlueskyConfigError,
    _coerce_handles,
    _is_valid_handle,
)
from backend.core.connectors.sources.bluesky.records import (
    _extract_embed,
    _extract_reply_refs,
    _row_from_feed_item,
    _stringify,
)
from backend.core.connectors.sources.bluesky.source import BlueskySource
from backend.core.connectors.sources.bluesky.spec import build_bluesky_spec
from backend.core.connectors.sources.bluesky.stream import BlueskyAuthorFeedStream

__all__ = [
    "BlueskyAuthorFeedStream",
    "BlueskyConfigError",
    "BlueskySource",
    "build_bluesky_spec",
    "_BSKY_BASE",
    "_DEFAULT_INITIAL_LOOKBACK_DAYS",
    "_DEFAULT_MAX_POSTS_PER_HANDLE",
    "_DEFAULT_OUTPUT_TABLE_NAME",
    "_DEFAULT_TIMEOUT_SECONDS",
    "_DEFAULT_USER_AGENT",
    "_GET_AUTHOR_FEED",
    "_HANDLE_PATTERN",
    "_MAX_HANDLES_PER_SOURCE",
    "_MAX_INITIAL_LOOKBACK_DAYS",
    "_MAX_MAX_POSTS_PER_HANDLE",
    "_MAX_TIMEOUT_SECONDS",
    "_MIN_INITIAL_LOOKBACK_DAYS",
    "_MIN_MAX_POSTS_PER_HANDLE",
    "_MIN_TIMEOUT_SECONDS",
    "_PAGE_LIMIT",
    "_coerce_handles",
    "_extract_embed",
    "_extract_reply_refs",
    "_is_valid_handle",
    "_row_from_feed_item",
    "_stringify",
]
