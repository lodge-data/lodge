"""Yahoo Finance public-API connector source.

Compatibility facade for the Yahoo Finance implementation. Importing this
module preserves the ``SourceRegistry`` side effect and helper symbols used by
existing tests and callers.
"""

from __future__ import annotations

import httpx

from backend.core.connectors.sources.yahoo_finance.config import (
    _DAILY_OR_WIDER_INTERVALS,
    _INTERVAL_SECONDS,
    _SUPPORTED_INTERVALS,
    _USER_AGENT,
    _YAHOO_CHART_URL,
    YahooFinanceConfigError,
    _normalize_interval,
)
from backend.core.connectors.sources.yahoo_finance.source import YahooFinanceSource
from backend.core.connectors.sources.yahoo_finance.spec import build_yahoo_finance_spec
from backend.core.connectors.sources.yahoo_finance.stream import YahooFinanceTickerStream

__all__ = [
    "YahooFinanceConfigError",
    "YahooFinanceSource",
    "YahooFinanceTickerStream",
    "build_yahoo_finance_spec",
    "httpx",
    "_DAILY_OR_WIDER_INTERVALS",
    "_INTERVAL_SECONDS",
    "_SUPPORTED_INTERVALS",
    "_USER_AGENT",
    "_YAHOO_CHART_URL",
    "_normalize_interval",
]
