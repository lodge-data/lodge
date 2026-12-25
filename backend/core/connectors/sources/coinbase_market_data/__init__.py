"""Coinbase public WebSocket market-data connector.

This module is the compatibility facade for the Coinbase implementation.
Importing it preserves the source-registry side effect and the public symbols
that existing tests and callers import directly.
"""

from __future__ import annotations

import httpx
import websockets

from backend.core.connectors.sources.coinbase_market_data.config import (
    _DEFAULT_CAPTURE_SECONDS,
    _DEFAULT_CHANNELS,
    _DEFAULT_MAX_RECORDS,
    _MAX_CAPTURE_SECONDS,
    _MAX_RECORDS_LIMIT,
    _MIN_CAPTURE_SECONDS,
    _PRODUCT_ID_RE,
    _REST_PRODUCT_URL,
    _SUPPORTED_CHANNELS,
    _USER_AGENT,
    _WS_URL,
    CoinbaseMarketDataConfigError,
    _bounded_int,
    _normalize_channels,
    _normalize_products,
    _parse_bool,
)
from backend.core.connectors.sources.coinbase_market_data.normalize import (
    _base_row,
    _event_id,
    _heartbeat_row,
    _iso_to_ms,
    _safe_float,
    _stable_json,
    _ticker_row,
    _trade_row,
    normalize_coinbase_message,
)
from backend.core.connectors.sources.coinbase_market_data.source import (
    CoinbaseMarketDataSource,
)
from backend.core.connectors.sources.coinbase_market_data.spec import (
    coinbase_market_data_config_spec,
)
from backend.core.connectors.sources.coinbase_market_data.stream import (
    CoinbaseMarketDataStream,
)

__all__ = [
    "CoinbaseMarketDataConfigError",
    "CoinbaseMarketDataSource",
    "CoinbaseMarketDataStream",
    "coinbase_market_data_config_spec",
    "httpx",
    "normalize_coinbase_message",
    "websockets",
    "_DEFAULT_CAPTURE_SECONDS",
    "_DEFAULT_CHANNELS",
    "_DEFAULT_MAX_RECORDS",
    "_MAX_CAPTURE_SECONDS",
    "_MAX_RECORDS_LIMIT",
    "_MIN_CAPTURE_SECONDS",
    "_PRODUCT_ID_RE",
    "_REST_PRODUCT_URL",
    "_SUPPORTED_CHANNELS",
    "_USER_AGENT",
    "_WS_URL",
    "_base_row",
    "_bounded_int",
    "_event_id",
    "_heartbeat_row",
    "_iso_to_ms",
    "_normalize_channels",
    "_normalize_products",
    "_parse_bool",
    "_safe_float",
    "_stable_json",
    "_ticker_row",
    "_trade_row",
]
