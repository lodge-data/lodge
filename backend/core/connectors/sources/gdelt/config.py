"""Configuration helpers for the GDELT source."""

from __future__ import annotations

from typing import Any

_GDELT_DOC_API = "https://api.gdeltproject.org/api/v2/doc/doc"
_DEFAULT_USER_AGENT = "Mozilla/5.0 (compatible; LodgeGDELTBot/1.0; +https://joinlodge.com)"
_DEFAULT_OUTPUT_TABLE_NAME = "gdelt_articles"
_DEFAULT_TIMEOUT_SECONDS = 60
_MIN_TIMEOUT_SECONDS = 5
_MAX_TIMEOUT_SECONDS = 120
_DEFAULT_MAX_ARTICLES_PER_QUERY = 100
_MIN_MAX_ARTICLES_PER_QUERY = 1
_MAX_MAX_ARTICLES_PER_QUERY = 250
_MAX_QUERIES_PER_SOURCE = 10
_MAX_QUERY_LENGTH = 2048
_AVAILABLE_TIMESPANS: tuple[str, ...] = (
    "15min",
    "1h",
    "6h",
    "12h",
    "1d",
    "3d",
    "1w",
    "2w",
    "1m",
    "3m",
)


#: GDELT asks for at most one DOC API request every five seconds. A source
#: with several queries fires them back to back, so without this gap every
#: request after the first comes back 429 and the sync yields nothing.
_REQUEST_GAP_SECONDS = 5.0


class GDELTFetchError(RuntimeError):
    """Every query of a run failed at the transport level.

    Raised so a run that fetched nothing because the provider refused is
    recorded as a failure. A run whose queries answered and simply had no
    new articles is a success and never raises.
    """

    def __init__(self, message: str, *, throttled: bool) -> None:
        super().__init__(message)
        self.throttled = throttled


class GDELTConfigError(ValueError):
    """Operator-supplied config is missing required fields or has a bad shape."""


def _coerce_queries(value: Any) -> list[str]:
    if not isinstance(value, list) or not value:
        raise GDELTConfigError(
            "config.queries must be a non-empty list of GDELT DOC API query strings."
        )
    cleaned: list[str] = []
    for entry in value:
        if not isinstance(entry, str):
            raise GDELTConfigError(f"config.queries contains non-string entry: {entry!r}")
        stripped = entry.strip()
        if not stripped:
            continue
        if len(stripped) > _MAX_QUERY_LENGTH:
            raise GDELTConfigError(f"config.queries entry exceeds {_MAX_QUERY_LENGTH} chars.")
        if stripped not in cleaned:
            cleaned.append(stripped)
    if not cleaned:
        raise GDELTConfigError("config.queries must contain at least one query.")
    if len(cleaned) > _MAX_QUERIES_PER_SOURCE:
        raise GDELTConfigError(
            f"config.queries has {len(cleaned)} entries; max "
            f"{_MAX_QUERIES_PER_SOURCE} per connector."
        )
    return cleaned


def _coerce_timespan(value: Any) -> str:
    if value is None:
        return "1d"
    if not isinstance(value, str):
        raise GDELTConfigError("config.timespan must be a string.")
    normalized = value.strip().lower()
    if normalized not in _AVAILABLE_TIMESPANS:
        raise GDELTConfigError(
            f"config.timespan {value!r} must be one of {list(_AVAILABLE_TIMESPANS)}."
        )
    return normalized
