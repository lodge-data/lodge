from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.coinbase_market_data import (
    CoinbaseMarketDataConfigError,
    CoinbaseMarketDataSource,
    normalize_coinbase_message,
)
from backend.core.connectors.sources.errors import ConnectorErrorKind

pytestmark = pytest.mark.unit


def _ticker_message() -> dict[str, Any]:
    return {
        "channel": "ticker_batch",
        "timestamp": "2026-05-07T15:00:01Z",
        "sequence_num": 101,
        "events": [
            {
                "type": "update",
                "tickers": [
                    {
                        "product_id": "BTC-USD",
                        "price": "64250.12",
                        "volume_24_h": "1201.25",
                        "time": "2026-05-07T15:00:00.123Z",
                    }
                ],
            }
        ],
    }


def _trade_message() -> dict[str, Any]:
    return {
        "channel": "market_trades",
        "timestamp": "2026-05-07T15:00:02Z",
        "sequence_num": 102,
        "events": [
            {
                "type": "update",
                "trades": [
                    {
                        "product_id": "ETH-USD",
                        "trade_id": "9283771",
                        "price": "3050.50",
                        "size": "0.42",
                        "side": "BUY",
                        "time": "2026-05-07T15:00:01.456Z",
                    }
                ],
            }
        ],
    }


def test_normalizes_advanced_ticker_batch_message() -> None:
    rows = normalize_coinbase_message(
        _ticker_message(),
        expected_channel="ticker_batch",
        received_at="2026-05-07T15:00:03+00:00",
    )

    assert len(rows) == 1
    row = rows[0]
    assert row["channel"] == "ticker_batch"
    assert row["product_id"] == "BTC-USD"
    assert row["price"] == 64250.12
    assert row["volume_24h"] == 1201.25
    assert row["event_time_ms"] > 0
    assert len(row["event_id"]) == 32


def test_normalizes_advanced_market_trade_message() -> None:
    rows = normalize_coinbase_message(
        _trade_message(),
        expected_channel="market_trades",
        received_at="2026-05-07T15:00:03+00:00",
    )

    assert len(rows) == 1
    row = rows[0]
    assert row["channel"] == "market_trades"
    assert row["product_id"] == "ETH-USD"
    assert row["trade_id"] == "9283771"
    assert row["price"] == 3050.50
    assert row["size"] == 0.42
    assert row["side"] == "BUY"


def test_normalizes_flat_exchange_style_ticker_message() -> None:
    rows = normalize_coinbase_message(
        {
            "type": "ticker",
            "product_id": "BTC-USD",
            "trade_id": 123,
            "price": "64000",
            "last_size": "0.1",
            "time": "2026-05-07T15:00:04Z",
        },
        expected_channel="ticker",
        received_at="2026-05-07T15:00:05+00:00",
    )

    assert len(rows) == 1
    assert rows[0]["channel"] == "ticker"
    assert rows[0]["product_id"] == "BTC-USD"
    assert rows[0]["trade_id"] == "123"
    assert rows[0]["last_size"] == 0.1


@pytest.mark.parametrize(
    "config",
    [
        {},
        {"product_ids": []},
        {"product_ids": ["BTC/USD"]},
        {"product_ids": ["BTC-USD?foo=bar"]},
        {"product_ids": ["BTC-USD"], "channels": ["user"]},
        {"product_ids": ["BTC-USD"], "capture_seconds": 1},
        {"product_ids": ["BTC-USD"], "max_records_per_sync": 0},
        {"product_ids": ["BTC-USD"], "materialize_tables": "false"},
    ],
)
def test_rejects_invalid_config(config: dict[str, Any]) -> None:
    with pytest.raises(CoinbaseMarketDataConfigError):
        CoinbaseMarketDataSource(credentials={}, config=config)


def test_preview_output_kinds_rejects_non_boolean_materialize_tables() -> None:
    with pytest.raises(CoinbaseMarketDataConfigError):
        CoinbaseMarketDataSource.preview_output_kinds({"materialize_tables": "false"})


def test_categorize_error_maps_rest_429_to_retryable_rate_limit() -> None:
    request = httpx.Request("GET", "https://api.exchange.coinbase.com/products/BTC-USD")
    response = httpx.Response(429, headers={"Retry-After": "6"}, request=request)
    error = CoinbaseMarketDataSource.categorize_error(
        httpx.HTTPStatusError("rate limited", request=request, response=response)
    )

    assert error.kind == ConnectorErrorKind.RATE_LIMITED.value
    assert error.retry_after == 6.0
    assert error.is_terminal is False


class _FakeWebSocket:
    def __init__(self, messages: list[dict[str, Any]]) -> None:
        self.messages = [json.dumps(message) for message in messages]
        self.sent: list[dict[str, Any]] = []

    async def __aenter__(self) -> "_FakeWebSocket":
        return self

    async def __aexit__(self, *_args: object) -> None:
        return None

    async def send(self, payload: str) -> None:
        self.sent.append(json.loads(payload))

    async def recv(self) -> str:
        if not self.messages:
            await asyncio.sleep(60)
        return self.messages.pop(0)


def test_stream_reads_bounded_websocket_capture(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _FakeWebSocket([_ticker_message()])

    from backend.core.connectors.sources import coinbase_market_data as coinbase_mod

    monkeypatch.setattr(coinbase_mod.websockets, "connect", lambda *_args, **_kwargs: fake)
    source = CoinbaseMarketDataSource(
        credentials={},
        config={
            "product_ids": ["btc-usd"],
            "channels": ["ticker_batch"],
            "capture_seconds": 2,
            "max_records_per_sync": 1,
            "materialize_tables": True,
        },
    )
    stream = source.streams()[0]

    async def _collect() -> list[dict[str, Any]]:
        return [record.data async for record in stream.read_records(sync_mode=SyncMode.INCREMENTAL)]

    rows = asyncio.run(_collect())

    assert fake.sent == [
        {
            "type": "subscribe",
            "channel": "ticker_batch",
            "product_ids": ["BTC-USD"],
        }
    ]
    assert len(rows) == 1
    assert rows[0]["product_id"] == "BTC-USD"
    assert source._accumulator["ticker_batch"][0]["event_id"] == rows[0]["event_id"]
    assert source.materialized_source_path(stream) == "coinbase_market_data:ticker_batch"


def test_stream_runtime_context_uses_live_capture_defaults() -> None:
    source = CoinbaseMarketDataSource(
        credentials={},
        config={
            "product_ids": ["BTC-USD"],
            "channels": ["ticker_batch"],
            "materialize_tables": True,
        },
    )

    source.set_runtime_context({"stream_trigger": True})

    assert source._capture_seconds == 30
    assert source._max_records_per_sync == 50_000
    assert source._stream_triggered is True


def test_stream_runtime_context_preserves_operator_limits() -> None:
    source = CoinbaseMarketDataSource(
        credentials={},
        config={
            "product_ids": ["BTC-USD"],
            "channels": ["ticker_batch"],
            "capture_seconds": 5,
            "max_records_per_sync": 12,
        },
    )

    source.set_runtime_context({"stream_trigger": True})

    assert source._capture_seconds == 5
    assert source._max_records_per_sync == 12


def test_stream_progress_reports_live_capture(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _FakeWebSocket([_ticker_message()])

    from backend.core.connectors.sources import coinbase_market_data as coinbase_mod

    monkeypatch.setattr(coinbase_mod.websockets, "connect", lambda *_args, **_kwargs: fake)
    source = CoinbaseMarketDataSource(
        credentials={},
        config={
            "product_ids": ["BTC-USD"],
            "channels": ["ticker_batch"],
            "capture_seconds": 2,
            "max_records_per_sync": 1,
        },
    )
    source.set_runtime_context({"stream_trigger": True})
    events: list[dict[str, Any]] = []
    source.set_progress_reporter(events.append)
    stream = source.streams()[0]

    async def _collect() -> list[dict[str, Any]]:
        return [record.data async for record in stream.read_records(sync_mode=SyncMode.INCREMENTAL)]

    rows = asyncio.run(_collect())

    assert len(rows) == 1
    assert [event["phase"] for event in events] == [
        "capturing_stream",
        "capturing_stream",
        "capturing_stream",
        "capturing_stream",
    ]
    assert events[-1]["counts"]["rows_emitted"] == 1
    assert events[-1]["counts"]["stream_triggered"] is True


def test_finalize_sync_uses_idempotent_tabular_commit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = CoinbaseMarketDataSource(
        credentials={},
        config={
            "product_ids": ["BTC-USD"],
            "channels": ["ticker"],
            "materialize_tables": True,
        },
    )
    rows = [
        {
            "event_id": "evt-1",
            "channel": "ticker",
            "product_id": "BTC-USD",
            "price": 64250.12,
            "event_time": "2026-05-07T15:00:00Z",
        }
    ]
    source._accumulator["ticker"] = rows
    calls: list[dict[str, Any]] = []

    def fake_commit_tabular_table(**kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs)
        return {
            "id": "table-1",
            "rows": len(kwargs["rows"]),
            "mode": kwargs["write_mode"],
            "display_name": kwargs["display_name"],
        }

    from backend.core.connectors.sources import tabular_sync

    monkeypatch.setattr(tabular_sync, "commit_tabular_table", fake_commit_tabular_table)

    result = source.finalize_sync(
        session_factory=lambda: None,
        connector=SimpleNamespace(id="connector-1", project_id="project-1"),
        processed_document_ids=[],
    )

    assert len(calls) == 1
    assert calls[0]["rows"] == rows
    assert calls[0]["display_name"] == "Coinbase ticker"
    assert calls[0]["source_path"] == "coinbase_market_data:ticker"
    assert calls[0]["key_columns"] == ["event_id"]
    assert calls[0]["write_mode"] == "append"
    assert result["coinbase_market_data"]["tables"] == [
        {
            "id": "table-1",
            "rows": 1,
            "mode": "append",
            "display_name": "Coinbase ticker",
            "channel": "ticker",
        }
    ]
    assert source._accumulator == {}


def test_bound_live_source_flushes_append_chunks_before_finalize(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = CoinbaseMarketDataSource(
        credentials={},
        config={
            "product_ids": ["BTC-USD"],
            "channels": ["ticker"],
            "materialize_tables": True,
        },
    )
    source.bind_runtime(
        session_factory=lambda: None,
        connector=SimpleNamespace(id="connector-1", project_id="project-1"),
    )
    calls: list[dict[str, Any]] = []

    def fake_commit_tabular_table(**kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs)
        return {
            "id": "table-1",
            "rows": len(kwargs["rows"]),
            "mode": kwargs["write_mode"],
            "display_name": kwargs["display_name"],
        }

    from backend.config import settings
    from backend.core.connectors.sources import tabular_sync

    monkeypatch.setattr(settings, "live_table_append_flush_rows", 2)
    monkeypatch.setattr(tabular_sync, "commit_tabular_table", fake_commit_tabular_table)

    for index in range(5):
        source.buffer_live_row(
            "ticker",
            {
                "event_id": f"evt-{index}",
                "channel": "ticker",
                "product_id": "BTC-USD",
                "price": 64000 + index,
                "event_time": f"2026-05-07T15:00:0{index}Z",
            },
        )

    assert [len(call["rows"]) for call in calls] == [2, 2]
    assert source._accumulator == {}

    result = source.finalize_sync(
        session_factory=lambda: None,
        connector=SimpleNamespace(id="connector-1", project_id="project-1"),
        processed_document_ids=[],
    )

    assert [len(call["rows"]) for call in calls] == [2, 2, 1]
    assert result["coinbase_market_data"]["tables"] == [
        {
            "id": "table-1",
            "rows": 5,
            "mode": "append",
            "display_name": "Coinbase ticker",
            "batches": 3,
            "flush_reasons": ["rows", "rows", "finalize"],
            "channel": "ticker",
        }
    ]
    assert source._append_buffers == {}


def test_heartbeat_subscription_omits_product_ids(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _FakeWebSocket(
        [
            {
                "channel": "heartbeats",
                "timestamp": "2026-05-07T15:00:00Z",
                "sequence_num": 55,
                "events": [
                    {
                        "current_time": "2026-05-07T15:00:00Z",
                        "heartbeat_counter": "77",
                    }
                ],
            }
        ]
    )

    from backend.core.connectors.sources import coinbase_market_data as coinbase_mod

    monkeypatch.setattr(coinbase_mod.websockets, "connect", lambda *_args, **_kwargs: fake)
    source = CoinbaseMarketDataSource(
        credentials={},
        config={
            "product_ids": ["BTC-USD"],
            "channels": ["heartbeats"],
            "capture_seconds": 2,
            "max_records_per_sync": 1,
        },
    )
    stream = source.streams()[0]

    async def _collect() -> list[dict[str, Any]]:
        return [record.data async for record in stream.read_records(sync_mode=SyncMode.INCREMENTAL)]

    rows = asyncio.run(_collect())

    assert fake.sent == [{"type": "subscribe", "channel": "heartbeats"}]
    assert rows[0]["heartbeat_counter"] == "77"
