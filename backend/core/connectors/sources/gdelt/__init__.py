"""GDELT DOC API connector source.

Compatibility facade for the GDELT implementation. Importing this module
preserves SourceRegistry registration and helper symbols used by tests and
existing callers.
"""

from __future__ import annotations

from backend.core.connectors.sources.gdelt.config import (
    _AVAILABLE_TIMESPANS,
    _DEFAULT_MAX_ARTICLES_PER_QUERY,
    _DEFAULT_OUTPUT_TABLE_NAME,
    _DEFAULT_TIMEOUT_SECONDS,
    _DEFAULT_USER_AGENT,
    _GDELT_DOC_API,
    _MAX_MAX_ARTICLES_PER_QUERY,
    _MAX_QUERIES_PER_SOURCE,
    _MAX_QUERY_LENGTH,
    _MAX_TIMEOUT_SECONDS,
    _MIN_MAX_ARTICLES_PER_QUERY,
    _MIN_TIMEOUT_SECONDS,
    _REQUEST_GAP_SECONDS,
    GDELTConfigError,
    GDELTFetchError,
    _coerce_queries,
    _coerce_timespan,
)
from backend.core.connectors.sources.gdelt.records import (
    _gdelt_seendate_to_iso,
    _row_from_article,
    _stringify,
)
from backend.core.connectors.sources.gdelt.source import GDELTSource
from backend.core.connectors.sources.gdelt.spec import build_gdelt_spec
from backend.core.connectors.sources.gdelt.stream import GDELTQueryStream

__all__ = [
    "GDELTConfigError",
    "GDELTFetchError",
    "_REQUEST_GAP_SECONDS",
    "GDELTQueryStream",
    "GDELTSource",
    "build_gdelt_spec",
    "_AVAILABLE_TIMESPANS",
    "_DEFAULT_MAX_ARTICLES_PER_QUERY",
    "_DEFAULT_OUTPUT_TABLE_NAME",
    "_DEFAULT_TIMEOUT_SECONDS",
    "_DEFAULT_USER_AGENT",
    "_GDELT_DOC_API",
    "_MAX_MAX_ARTICLES_PER_QUERY",
    "_MAX_QUERIES_PER_SOURCE",
    "_MAX_QUERY_LENGTH",
    "_MAX_TIMEOUT_SECONDS",
    "_MIN_MAX_ARTICLES_PER_QUERY",
    "_MIN_TIMEOUT_SECONDS",
    "_coerce_queries",
    "_coerce_timespan",
    "_gdelt_seendate_to_iso",
    "_row_from_article",
    "_stringify",
]
