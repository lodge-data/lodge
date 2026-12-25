"""Configuration helpers for the USGS earthquakes source."""

from __future__ import annotations

from typing import Any

_USGS_BASE = "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary"
_USER_AGENT = "Mozilla/5.0 (compatible; LodgeConnectorBot/1.0; +https://lodgelabs.ai)"
_SUPPORTED_FEEDS = ("all_hour", "all_day", "all_week", "all_month")


class UsgsEarthquakesConfigError(ValueError):
    """Operator-supplied config is missing or rejected at validation."""


def _feed_error(value: Any) -> str:
    return f"config.feed must be one of {_SUPPORTED_FEEDS}; got {value!r}"


def _normalize_feed(value: Any) -> str:
    if value is None:
        return "all_day"
    if not isinstance(value, str):
        raise UsgsEarthquakesConfigError(_feed_error(value))
    normalized = value.strip().lower()
    if normalized not in _SUPPORTED_FEEDS:
        raise UsgsEarthquakesConfigError(_feed_error(value))
    return normalized
