"""Configuration helpers for the Coinbase market-data connector."""

from __future__ import annotations

import re
from typing import Any

_REST_PRODUCT_URL = "https://api.exchange.coinbase.com/products/{product_id}"
_WS_URL = "wss://advanced-trade-ws.coinbase.com"
_USER_AGENT = "Mozilla/5.0 (compatible; LodgeConnectorBot/1.0; +https://lodgelabs.ai)"
_SUPPORTED_CHANNELS = ("ticker_batch", "ticker", "market_trades", "heartbeats")
_DEFAULT_CHANNELS = ("ticker_batch", "market_trades", "heartbeats")
_DEFAULT_CAPTURE_SECONDS = 15
_DEFAULT_STREAM_CAPTURE_SECONDS = 30
_MIN_CAPTURE_SECONDS = 2
_MAX_CAPTURE_SECONDS = 300
_DEFAULT_MAX_RECORDS = 1000
_MAX_RECORDS_LIMIT = 50_000
_PRODUCT_ID_RE = re.compile(r"^[A-Z0-9][A-Z0-9-]{0,31}$")


class CoinbaseMarketDataConfigError(ValueError):
    """Operator-supplied Coinbase market-data config is invalid."""


def _normalize_products(raw: Any) -> list[str]:
    if not isinstance(raw, list) or not raw:
        raise CoinbaseMarketDataConfigError(
            "Coinbase Market Data requires config.product_ids to be a non-empty list "
            "of products such as ['BTC-USD', 'ETH-USD']."
        )
    products: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            raise CoinbaseMarketDataConfigError(
                f"config.product_ids contains invalid entry: {item!r}"
            )
        product = item.strip().upper()
        if not _PRODUCT_ID_RE.fullmatch(product):
            raise CoinbaseMarketDataConfigError(
                f"config.product_ids entry {item!r} is not a Coinbase product id"
            )
        if product not in products:
            products.append(product)
    return products


def _normalize_channels(raw: Any) -> list[str]:
    if raw is None:
        return list(_DEFAULT_CHANNELS)
    if not isinstance(raw, list) or not raw:
        raise CoinbaseMarketDataConfigError(
            "config.channels must be a non-empty list of supported public channels"
        )
    channels: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            raise CoinbaseMarketDataConfigError(f"config.channels contains invalid entry: {item!r}")
        channel = item.strip().lower()
        if channel not in _SUPPORTED_CHANNELS:
            raise CoinbaseMarketDataConfigError(
                "config.channels must contain only ticker_batch, ticker, "
                "market_trades, or heartbeats"
            )
        if channel not in channels:
            channels.append(channel)
    return channels


def _bounded_int(
    raw: Any,
    *,
    field_name: str,
    default: int,
    minimum: int,
    maximum: int,
) -> int:
    if raw is None:
        return default
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise CoinbaseMarketDataConfigError(
            f"config.{field_name} must be an integer between {minimum} and {maximum}"
        )
    if raw < minimum or raw > maximum:
        raise CoinbaseMarketDataConfigError(
            f"config.{field_name} must be between {minimum} and {maximum}"
        )
    return raw


def _parse_bool(raw: Any, *, field_name: str, default: bool) -> bool:
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    raise CoinbaseMarketDataConfigError(f"config.{field_name} must be a boolean")
