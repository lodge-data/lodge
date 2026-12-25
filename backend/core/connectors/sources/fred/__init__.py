"""FRED (St. Louis Fed) economic data connector source.

Compatibility facade for the FRED implementation. Importing this module
preserves the ``SourceRegistry`` side effect and the helper symbols used by
existing tests and callers.
"""

from __future__ import annotations

from backend.core.connectors.sources.fred.config import (
    _DATE_PATTERN,
    _DEFAULT_OUTPUT_TABLE_NAME,
    _DEFAULT_TIMEOUT_SECONDS,
    _DEFAULT_USER_AGENT,
    _FRED_BASE,
    _MAX_SERIES_PER_SOURCE,
    _MAX_TIMEOUT_SECONDS,
    _MIN_TIMEOUT_SECONDS,
    _SERIES_ID_PATTERN,
    FREDConfigError,
    _coerce_observation_start,
    _coerce_series_ids,
)
from backend.core.connectors.sources.fred.records import (
    _parse_value,
    _row_from_observation,
)
from backend.core.connectors.sources.fred.source import FREDSource
from backend.core.connectors.sources.fred.spec import build_fred_spec
from backend.core.connectors.sources.fred.stream import FREDSeriesStream

__all__ = [
    "FREDConfigError",
    "FREDSeriesStream",
    "FREDSource",
    "build_fred_spec",
    "_DATE_PATTERN",
    "_DEFAULT_OUTPUT_TABLE_NAME",
    "_DEFAULT_TIMEOUT_SECONDS",
    "_DEFAULT_USER_AGENT",
    "_FRED_BASE",
    "_MAX_SERIES_PER_SOURCE",
    "_MAX_TIMEOUT_SECONDS",
    "_MIN_TIMEOUT_SECONDS",
    "_SERIES_ID_PATTERN",
    "_coerce_observation_start",
    "_coerce_series_ids",
    "_parse_value",
    "_row_from_observation",
]
