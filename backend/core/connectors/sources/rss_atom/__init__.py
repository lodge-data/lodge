"""RSS / Atom feed connector source facade."""

from __future__ import annotations

import feedparser  # type: ignore[import-untyped]
import httpx

from backend.core.connectors.sources.rss_atom.config import (
    RSSAtomConfigError,
    _is_safe_feed_url,
    _strip_url_credentials,
)
from backend.core.connectors.sources.rss_atom.records import (
    _build_entry_id,
    _extract_enclosure,
    _extract_tags,
    _row_from_entry,
    _struct_time_to_iso,
)
from backend.core.connectors.sources.rss_atom.source import RSSAtomSource
from backend.core.connectors.sources.rss_atom.stream import RSSAtomEntriesStream

__all__ = [
    "RSSAtomConfigError",
    "RSSAtomEntriesStream",
    "RSSAtomSource",
    "_build_entry_id",
    "_extract_enclosure",
    "_extract_tags",
    "_is_safe_feed_url",
    "_row_from_entry",
    "_strip_url_credentials",
    "_struct_time_to_iso",
    "feedparser",
    "httpx",
]
