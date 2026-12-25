from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest

from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.errors import ConnectorErrorKind
from backend.core.connectors.sources.yahoo_finance import (
    YahooFinanceConfigError,
    YahooFinanceSource,
)


class _FakeResponse:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload
        self.status_code = 200

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, Any]:
        return self._payload


class _FakeAsyncClient:
    requests: list[dict[str, Any]] = []

    def __init__(self, *_args: Any, **_kwargs: Any) -> None:
        return None

    async def __aenter__(self) -> "_FakeAsyncClient":
        return self

    async def __aexit__(self, *_args: Any) -> None:
        return None

    async def request(self, method: str, url: str, **kwargs: Any) -> _FakeResponse:
        assert method == "GET"
        params = kwargs.get("params") or {}
        self.requests.append({"url": url, "params": dict(params)})
        return _FakeResponse(
            {
                "chart": {
                    "result": [
                        {
                            "timestamp": [1_777_800_000, 1_777_800_300],
                            "indicators": {
                                "quote": [
                                    {
                                        "open": [101.0, 102.0],
                                        "high": [103.0, 104.0],
                                        "low": [99.0, 100.0],
                                        "close": [102.5, 103.5],
                                        "volume": [1000, 1200],
                                    }
                                ]
                            },
                        }
                    ]
                }
            }
        )


def test_default_daily_stream_preserves_existing_identity() -> None:
    source = YahooFinanceSource(credentials={}, config={"tickers": ["aapl"]})
    stream = source.streams()[0]

    assert stream.name == "AAPL"
    assert stream.primary_key == ["ticker", "date"]
    assert stream.cursor_field == "date"
    assert source.materialized_source_path(stream) == "yahoo_finance:AAPL"


def test_intraday_stream_uses_interval_name_and_timestamp_identity() -> None:
    source = YahooFinanceSource(
        credentials={},
        config={"tickers": ["aapl"], "interval": "5m"},
    )
    stream = source.streams()[0]

    assert stream.name == "AAPL_5m"
    assert stream.primary_key == ["ticker", "timestamp"]
    assert stream.cursor_field == "timestamp"
    assert source.materialized_source_path(stream) == "yahoo_finance:AAPL_5m"


def test_invalid_interval_is_rejected() -> None:
    with pytest.raises(YahooFinanceConfigError, match="config.interval"):
        YahooFinanceSource(credentials={}, config={"tickers": ["AAPL"], "interval": "13m"})


def test_categorize_error_maps_429_to_retryable_rate_limit() -> None:
    request = httpx.Request("GET", "https://query1.finance.yahoo.com/v8/finance/chart/AAPL")
    response = httpx.Response(429, headers={"Retry-After": "7"}, request=request)
    error = YahooFinanceSource.categorize_error(
        httpx.HTTPStatusError("rate limited", request=request, response=response)
    )

    assert error.kind == ConnectorErrorKind.RATE_LIMITED.value
    assert error.retry_after == 7.0
    assert error.is_terminal is False


def test_intraday_read_records_uses_timestamp_cursor(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.core.connectors.sources import yahoo_finance as yahoo_mod

    _FakeAsyncClient.requests = []
    monkeypatch.setattr(yahoo_mod.httpx, "AsyncClient", _FakeAsyncClient)
    source = YahooFinanceSource(
        credentials={},
        config={"tickers": ["AAPL"], "interval": "5m", "materialize_tables": True},
    )
    stream = source.streams()[0]

    async def _collect() -> list[dict[str, Any]]:
        return [
            record.data
            async for record in stream.read_records(
                sync_mode=SyncMode.INCREMENTAL,
                stream_state={"timestamp": 1_777_799_700},
            )
        ]

    rows = asyncio.run(_collect())

    assert _FakeAsyncClient.requests[0]["params"]["interval"] == "5m"
    assert _FakeAsyncClient.requests[0]["params"]["period1"] == "1777799400"
    assert "range" not in _FakeAsyncClient.requests[0]["params"]
    assert rows[0]["ticker"] == "AAPL"
    assert rows[0]["timestamp"] == 1_777_800_000
    assert rows[0]["interval"] == "5m"
    assert source._accumulator["AAPL_5m"][0]["timestamp"] == 1_777_800_000
    assert source._stream_meta["AAPL_5m"]["primary_key"] == ["ticker", "timestamp"]
    assert stream.get_updated_state({}, rows[-1]) == {"timestamp": 1_777_800_300}
