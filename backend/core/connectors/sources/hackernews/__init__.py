"""Hacker News connector source.

Compatibility facade for the Hacker News implementation. Importing this module
preserves SourceRegistry registration and helper symbols used by tests and
existing callers.
"""

from __future__ import annotations

from backend.core.connectors.sources.hackernews.config import (
    _AVAILABLE_STREAMS,
    _DEFAULT_MAX_ITEMS_PER_STREAM,
    _DEFAULT_OUTPUT_TABLE_NAME,
    _DEFAULT_STREAMS,
    _DEFAULT_TIMEOUT_SECONDS,
    _DEFAULT_USER_AGENT,
    _HN_BASE,
    _ITEM_FETCH_CONCURRENCY,
    _MAX_MAX_ITEMS_PER_STREAM,
    _MAX_TIMEOUT_SECONDS,
    _MIN_MAX_ITEMS_PER_STREAM,
    _MIN_TIMEOUT_SECONDS,
    HackerNewsConfigError,
    _coerce_stream_list,
)
from backend.core.connectors.sources.hackernews.records import _row_from_item, _unix_to_iso
from backend.core.connectors.sources.hackernews.source import HackerNewsSource
from backend.core.connectors.sources.hackernews.spec import build_hackernews_spec
from backend.core.connectors.sources.hackernews.stream import HackerNewsRankingStream

__all__ = [
    "HackerNewsConfigError",
    "HackerNewsRankingStream",
    "HackerNewsSource",
    "build_hackernews_spec",
    "_AVAILABLE_STREAMS",
    "_DEFAULT_MAX_ITEMS_PER_STREAM",
    "_DEFAULT_OUTPUT_TABLE_NAME",
    "_DEFAULT_STREAMS",
    "_DEFAULT_TIMEOUT_SECONDS",
    "_DEFAULT_USER_AGENT",
    "_HN_BASE",
    "_ITEM_FETCH_CONCURRENCY",
    "_MAX_MAX_ITEMS_PER_STREAM",
    "_MAX_TIMEOUT_SECONDS",
    "_MIN_MAX_ITEMS_PER_STREAM",
    "_MIN_TIMEOUT_SECONDS",
    "_coerce_stream_list",
    "_row_from_item",
    "_unix_to_iso",
]
