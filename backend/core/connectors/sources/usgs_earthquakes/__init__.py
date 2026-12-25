"""USGS earthquake catalog connector source.

Compatibility facade for the USGS earthquakes implementation. Importing this
module preserves SourceRegistry registration and helper symbols used by tests
and existing callers.
"""

from __future__ import annotations

from backend.core.connectors.sources.usgs_earthquakes.config import (
    _SUPPORTED_FEEDS,
    _USER_AGENT,
    _USGS_BASE,
    UsgsEarthquakesConfigError,
    _feed_error,
    _normalize_feed,
)
from backend.core.connectors.sources.usgs_earthquakes.records import (
    _CAMEL_BOUNDARY_RE,
    _NUMERIC_COLUMNS,
    _coerce_numeric,
    _normalize_column_name,
    iter_earthquake_rows,
)
from backend.core.connectors.sources.usgs_earthquakes.source import UsgsEarthquakesSource
from backend.core.connectors.sources.usgs_earthquakes.spec import build_usgs_earthquakes_spec
from backend.core.connectors.sources.usgs_earthquakes.stream import UsgsEarthquakesStream

__all__ = [
    "UsgsEarthquakesConfigError",
    "UsgsEarthquakesSource",
    "UsgsEarthquakesStream",
    "build_usgs_earthquakes_spec",
    "iter_earthquake_rows",
    "_CAMEL_BOUNDARY_RE",
    "_NUMERIC_COLUMNS",
    "_SUPPORTED_FEEDS",
    "_USER_AGENT",
    "_USGS_BASE",
    "_coerce_numeric",
    "_feed_error",
    "_normalize_column_name",
    "_normalize_feed",
]
