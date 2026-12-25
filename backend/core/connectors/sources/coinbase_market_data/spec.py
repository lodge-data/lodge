"""Config spec for the Coinbase market-data connector."""

from __future__ import annotations

from backend.core.connectors.sources.coinbase_market_data.config import (
    _DEFAULT_CAPTURE_SECONDS,
    _DEFAULT_CHANNELS,
    _DEFAULT_MAX_RECORDS,
    _MAX_CAPTURE_SECONDS,
    _MAX_RECORDS_LIMIT,
    _MIN_CAPTURE_SECONDS,
)
from backend.core.connectors.sources.spec import ConfigSpec


def coinbase_market_data_config_spec(connector_type: str) -> ConfigSpec:
    return ConfigSpec(
        connector_type=connector_type,
        display_name="Coinbase Market Data",
        documentation_url=(
            "https://docs.cdp.coinbase.com/coinbase-app/advanced-trade-apis/guides/websocket"
        ),
        config_schema={
            "type": "object",
            "required": ["product_ids"],
            "properties": {
                "product_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "title": "Markets",
                    "description": "One market per line, for example BTC-USD, ETH-USD, or SOL-USD.",
                    "x-lodge-ui": {
                        "placeholder": "BTC-USD\nETH-USD\nSOL-USD",
                    },
                },
                "channels": {
                    "type": "array",
                    "items": {"type": "string"},
                    "default": list(_DEFAULT_CHANNELS),
                    "title": "Data to collect",
                    "description": (
                        "Leave this alone unless you need trades or heartbeat diagnostics."
                    ),
                    "x-lodge-ui": {"advanced": True},
                },
                "capture_seconds": {
                    "type": "integer",
                    "default": _DEFAULT_CAPTURE_SECONDS,
                    "minimum": _MIN_CAPTURE_SECONDS,
                    "maximum": _MAX_CAPTURE_SECONDS,
                    "title": "Listen time",
                    "description": "How many seconds each test or scheduled sync listens.",
                    "x-lodge-ui": {"advanced": True},
                },
                "max_records_per_sync": {
                    "type": "integer",
                    "default": _DEFAULT_MAX_RECORDS,
                    "minimum": 1,
                    "maximum": _MAX_RECORDS_LIMIT,
                    "title": "Record limit",
                    "description": "Stops each sync after this many market-data messages.",
                    "x-lodge-ui": {"advanced": True},
                },
                "materialize_tables": {
                    "type": "boolean",
                    "default": True,
                    "title": "Save captured data as tables",
                    "x-lodge-ui": {"advanced": True},
                },
            },
        },
        credentials_schema={"type": "object", "properties": {}},
        features={
            "supports_check_connection": True,
            "supports_incremental": True,
            "default_state_mode": "internal",
            "trigger_modes": ["scheduled", "manual", "stream"],
            "supports_live_capture": True,
            "supports_streaming": True,
            "default_sync_interval_minutes": 5,
            "minimum_sync_interval_minutes": 5,
            "tight_polling_creates_new_rows": True,
            "rate_limit_notes": (
                "Public WebSocket market-data feed; keep product/channel "
                "allowlists small for live testing."
            ),
        },
        handler_categories=[],
    )
