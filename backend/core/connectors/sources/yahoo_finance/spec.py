"""Config spec for the Yahoo Finance source."""

from __future__ import annotations

from backend.core.connectors.sources.spec import ConfigSpec
from backend.core.connectors.sources.yahoo_finance.config import _SUPPORTED_INTERVALS


def build_yahoo_finance_spec(connector_type: str) -> ConfigSpec:
    return ConfigSpec(
        connector_type=connector_type,
        display_name="Yahoo Finance",
        documentation_url="https://query1.finance.yahoo.com/v8/finance/chart/AAPL",
        config_schema={
            "type": "object",
            "required": ["tickers"],
            "properties": {
                "tickers": {
                    "type": "array",
                    "items": {"type": "string"},
                    "title": "Tickers",
                    "description": (
                        "Allowlist of ticker symbols (e.g. AAPL, MSFT, "
                        "GOOGL, ^GSPC). One DataTable per ticker."
                    ),
                },
                "range": {
                    "type": "string",
                    "default": "3mo",
                    "enum": [
                        "1d",
                        "5d",
                        "1mo",
                        "3mo",
                        "6mo",
                        "1y",
                        "2y",
                        "5y",
                        "10y",
                        "ytd",
                        "max",
                    ],
                    "title": "Initial range",
                    "description": (
                        "How far back the first sync fetches. "
                        "Subsequent syncs only fetch bars past the last seen date."
                    ),
                },
                "interval": {
                    "type": "string",
                    "default": "1d",
                    "enum": list(_SUPPORTED_INTERVALS),
                    "title": "Bar interval",
                    "description": (
                        "Use intraday intervals like 1m, 5m, 15m, or 60m "
                        "for live-ish polling. Intraday rows are keyed by "
                        "ticker+timestamp; daily rows stay keyed by ticker+date."
                    ),
                },
                "materialize_tables": {
                    "type": "boolean",
                    "default": True,
                    "title": "Materialize as DataTables",
                    "description": (
                        "When on, daily bars land as DataTable rows "
                        "(commit_upsert keyed on ticker+date). When off, only "
                        "the Document representation is ingested."
                    ),
                },
            },
        },
        credentials_schema={"type": "object", "properties": {}},
        features={
            "supports_check_connection": True,
            "supports_incremental": True,
            "default_state_mode": "internal",
            "trigger_modes": ["scheduled", "manual"],
            "default_sync_interval_minutes": 60,
            "minimum_sync_interval_minutes": 5,
            "tight_polling_creates_new_rows": True,
            "rate_limit_notes": (
                "Yahoo public chart data is polling-based. Tight schedules "
                "only create new stock rows when an intraday interval is selected."
            ),
        },
        handler_categories=[],
    )
