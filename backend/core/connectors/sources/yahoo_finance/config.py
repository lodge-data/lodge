"""Configuration helpers for the Yahoo Finance source."""

from __future__ import annotations

from typing import Any

_YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
_USER_AGENT = "Mozilla/5.0 (compatible; LodgeConnectorBot/1.0; +https://lodgelabs.ai)"
_SUPPORTED_INTERVALS = (
    "1m",
    "2m",
    "5m",
    "15m",
    "30m",
    "60m",
    "90m",
    "1h",
    "1d",
    "5d",
    "1wk",
    "1mo",
    "3mo",
)
_DAILY_OR_WIDER_INTERVALS = {"1d", "5d", "1wk", "1mo", "3mo"}
_INTERVAL_SECONDS = {
    "1m": 60,
    "2m": 120,
    "5m": 300,
    "15m": 900,
    "30m": 1_800,
    "60m": 3_600,
    "90m": 5_400,
    "1h": 3_600,
    "1d": 86_400,
    "5d": 432_000,
    "1wk": 604_800,
    "1mo": 2_592_000,
    "3mo": 7_776_000,
}


class YahooFinanceConfigError(ValueError):
    """Operator-supplied config is missing required fields."""


def _normalize_interval(value: Any) -> str:
    if value is None:
        return "1d"
    if not isinstance(value, str) or not value.strip():
        raise YahooFinanceConfigError("config.interval must be a supported Yahoo interval")
    interval = value.strip().lower()
    if interval not in _SUPPORTED_INTERVALS:
        raise YahooFinanceConfigError(
            f"config.interval must be one of {', '.join(_SUPPORTED_INTERVALS)}"
        )
    return interval
