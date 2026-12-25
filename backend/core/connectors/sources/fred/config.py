"""Configuration helpers for the FRED source."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

_FRED_BASE = "https://api.stlouisfed.org/fred"
_DEFAULT_USER_AGENT = "Mozilla/5.0 (compatible; LodgeFREDBot/1.0; +https://joinlodge.com)"
_DEFAULT_OUTPUT_TABLE_NAME = "fred_observations"
_DEFAULT_TIMEOUT_SECONDS = 30
_MIN_TIMEOUT_SECONDS = 5
_MAX_TIMEOUT_SECONDS = 120
_MAX_SERIES_PER_SOURCE = 50
_SERIES_ID_PATTERN = "^[A-Za-z0-9_]{1,64}$"
_DATE_PATTERN = "^\\d{4}-\\d{2}-\\d{2}$"


class FREDConfigError(ValueError):
    """Operator-supplied config is missing required fields or has a bad shape."""


def _coerce_series_ids(value: Any) -> list[str]:
    if not isinstance(value, list) or not value:
        raise FREDConfigError(
            "config.series_ids must be a non-empty list of FRED series identifiers."
        )
    cleaned: list[str] = []
    for entry in value:
        if not isinstance(entry, str):
            raise FREDConfigError(f"config.series_ids contains non-string entry: {entry!r}")
        stripped = entry.strip()
        if not stripped:
            continue
        if not all(c.isalnum() or c == "_" for c in stripped):
            raise FREDConfigError(
                f"config.series_ids entry {entry!r} must be alphanumeric "
                "plus underscore (FRED identifier format)."
            )
        if stripped not in cleaned:
            cleaned.append(stripped)
    if not cleaned:
        raise FREDConfigError("config.series_ids must contain at least one identifier.")
    if len(cleaned) > _MAX_SERIES_PER_SOURCE:
        raise FREDConfigError(
            f"config.series_ids contains {len(cleaned)} entries; max "
            f"{_MAX_SERIES_PER_SOURCE} per connector. Split into multiple "
            "connectors for larger sets."
        )
    return cleaned


def _coerce_observation_start(value: Any) -> Optional[str]:
    """Validate optional ISO date (YYYY-MM-DD) for the initial backfill window."""

    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise FREDConfigError("config.observation_start must be a string in YYYY-MM-DD form.")
    stripped = value.strip()
    try:
        datetime.strptime(stripped, "%Y-%m-%d")
    except ValueError as exc:
        raise FREDConfigError(
            f"config.observation_start {value!r} is not a valid YYYY-MM-DD date."
        ) from exc
    return stripped
