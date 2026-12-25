"""Wikidata SPARQL connector source.

Compatibility facade for the Wikidata implementation. Importing this module
preserves the ``SourceRegistry`` side effect and helper symbols used by tests
and existing callers.
"""

from __future__ import annotations

import httpx

from backend.core.connectors.sources.wikidata.config import (
    _DEFAULT_MAX_RESULTS,
    _DEFAULT_OUTPUT_TABLE_NAME,
    _DEFAULT_TIMEOUT_SECONDS,
    _DEFAULT_USER_AGENT,
    _FIRST_STATEMENT_RE,
    _MAX_MAX_RESULTS,
    _MAX_QUERY_LENGTH,
    _MAX_TIMEOUT_SECONDS,
    _MIN_MAX_RESULTS,
    _MIN_TIMEOUT_SECONDS,
    _SPARQL_VAR_RE,
    _WIKIDATA_SPARQL_ENDPOINT,
    WikidataConfigError,
    _coerce_primary_key_var,
    _coerce_query,
)
from backend.core.connectors.sources.wikidata.records import (
    _extract_binding_value,
    _pick_primary_key_var,
    _row_from_binding,
)
from backend.core.connectors.sources.wikidata.source import WikidataSource
from backend.core.connectors.sources.wikidata.spec import build_wikidata_spec
from backend.core.connectors.sources.wikidata.stream import WikidataQueryStream

__all__ = [
    "WikidataConfigError",
    "WikidataQueryStream",
    "WikidataSource",
    "build_wikidata_spec",
    "httpx",
    "_DEFAULT_MAX_RESULTS",
    "_DEFAULT_OUTPUT_TABLE_NAME",
    "_DEFAULT_TIMEOUT_SECONDS",
    "_DEFAULT_USER_AGENT",
    "_FIRST_STATEMENT_RE",
    "_MAX_MAX_RESULTS",
    "_MAX_QUERY_LENGTH",
    "_MAX_TIMEOUT_SECONDS",
    "_MIN_MAX_RESULTS",
    "_MIN_TIMEOUT_SECONDS",
    "_SPARQL_VAR_RE",
    "_WIKIDATA_SPARQL_ENDPOINT",
    "_coerce_primary_key_var",
    "_coerce_query",
    "_extract_binding_value",
    "_pick_primary_key_var",
    "_row_from_binding",
]
