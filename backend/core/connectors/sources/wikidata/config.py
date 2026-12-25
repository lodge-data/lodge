"""Configuration helpers for the Wikidata source."""

from __future__ import annotations

import re
from typing import Any, Optional

_WIKIDATA_SPARQL_ENDPOINT = "https://query.wikidata.org/sparql"
_DEFAULT_USER_AGENT = "Mozilla/5.0 (compatible; LodgeWikidataBot/1.0; +https://joinlodge.com)"
_DEFAULT_OUTPUT_TABLE_NAME = "wikidata_results"
_DEFAULT_TIMEOUT_SECONDS = 60
_MIN_TIMEOUT_SECONDS = 5
_MAX_TIMEOUT_SECONDS = 120
_DEFAULT_MAX_RESULTS = 10_000
_MIN_MAX_RESULTS = 1
_MAX_MAX_RESULTS = 100_000
_MAX_QUERY_LENGTH = 65_536
_FIRST_STATEMENT_RE = re.compile(
    r"^\s*(?:PREFIX\s+\S+:\s*<[^>]+>\s*|#[^\n]*\n)*\s*(?P<kw>[A-Za-z]+)",
    re.DOTALL,
)
_SPARQL_VAR_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class WikidataConfigError(ValueError):
    """Operator-supplied config is missing required fields or has a bad shape."""


def _coerce_query(value: Any) -> str:
    if not isinstance(value, str):
        raise WikidataConfigError("config.query must be a string (SPARQL SELECT).")
    stripped = value.strip()
    if not stripped:
        raise WikidataConfigError("config.query must not be empty.")
    if len(stripped) > _MAX_QUERY_LENGTH:
        raise WikidataConfigError(f"config.query exceeds {_MAX_QUERY_LENGTH} characters.")
    match = _FIRST_STATEMENT_RE.match(stripped)
    if match is None:
        raise WikidataConfigError("config.query must start with SELECT (after any PREFIX lines).")
    kw = match.group("kw").upper()
    if kw != "SELECT":
        raise WikidataConfigError(
            f"config.query must be a SELECT query (got {kw}); "
            "CONSTRUCT/DESCRIBE/ASK return RDF graphs and INSERT/DELETE "
            "are not supported on the public endpoint."
        )
    return stripped


def _coerce_primary_key_var(value: Any) -> Optional[str]:
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise WikidataConfigError("config.primary_key_var must be a string.")
    stripped = value.strip().lstrip("?$")
    if not stripped:
        return None
    if not _SPARQL_VAR_RE.match(stripped):
        raise WikidataConfigError(
            f"config.primary_key_var {value!r} is not a valid SPARQL "
            "variable name (alphanumeric + underscore, starting with a "
            "letter or underscore)."
        )
    return stripped
