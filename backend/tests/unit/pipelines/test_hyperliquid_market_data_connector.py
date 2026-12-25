from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.hyperliquid_market_data import (
    HyperliquidMarketDataConfigError,
    HyperliquidMarketDataSource,
)

pytestmark = pytest.mark.unit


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


def test_defaults_to_symbols_needed_for_market_prompts() -> None:
    source = HyperliquidMarketDataSource(credentials={}, config={})

    assert source._symbols == ["BTC", "SOL", "HYPE"]
    assert source._capture_seconds == 30
    assert source._max_records_per_sync == 50_000


@pytest.mark.parametrize(
    "config",
    [
        {"symbols": []},
        {"symbols": [""]},
        {"symbols": ["BTC"], "capture_seconds": 1},
        {"symbols": ["BTC"], "max_records_per_sync": 0},
        {"symbols": ["BTC"], "materialize_tables": "true"},
    ],
)
def test_rejects_invalid_config(config: dict[str, Any]) -> None:
    with pytest.raises(HyperliquidMarketDataConfigError):
        HyperliquidMarketDataSource(credentials={}, config=config)


def test_stream_reads_all_mids_for_allowlisted_symbols(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _FakeWebSocket(
        [
            {"channel": "subscriptionResponse", "data": {"type": "allMids"}},
            {
                "channel": "allMids",
                "data": {"mids": {"BTC": "101.25", "SOL": "22.5", "HYPE": "40.75", "@107": "1"}},
            },
        ]
    )

    from backend.core.connectors.sources import hyperliquid_market_data as hyperliquid_mod

    monkeypatch.setattr(hyperliquid_mod.websockets, "connect", lambda *_args, **_kwargs: fake)
    source = HyperliquidMarketDataSource(
        credentials={},
        config={
            "symbols": ["BTC", "HYPE"],
            "capture_seconds": 2,
            "max_records_per_sync": 2,
        },
    )
    source.set_runtime_context({"stream_trigger": True})
    events: list[dict[str, Any]] = []
    source.set_progress_reporter(events.append)
    stream = source.streams()[0]

    async def _collect() -> list[dict[str, Any]]:
        return [record.data async for record in stream.read_records(sync_mode=SyncMode.INCREMENTAL)]

    rows = asyncio.run(_collect())

    assert fake.sent == [
        {
            "method": "subscribe",
            "subscription": {"type": "allMids", "dex": ""},
        }
    ]
    assert [row["symbol"] for row in rows] == ["BTC", "HYPE"]
    assert rows[1]["price"] == 40.75
    assert "@107" not in {row["symbol"] for row in rows}
    assert source._accumulator["all_mids"][0]["symbol"] == "BTC"
    assert events[-1]["counts"]["stream_triggered"] is True


def test_preview_sync_uses_current_all_mids_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.core.connectors.sources import hyperliquid_market_data as hyperliquid_mod

    async def fake_fetch_all_mids_snapshot(*, dex: str) -> dict[str, Any]:
        assert dex == ""
        return {"BTC": "101.25", "SOL": "22.5", "HYPE": "40.75", "@107": "1"}

    monkeypatch.setattr(
        hyperliquid_mod,
        "_fetch_all_mids_snapshot",
        fake_fetch_all_mids_snapshot,
    )
    source = HyperliquidMarketDataSource(
        credentials={},
        config={"symbols": ["BTC", "SOL", "HYPE"]},
    )

    preview = asyncio.run(
        source.preview_sync(
            session_factory=lambda: None,
            connector=None,
            streams=source.streams(),
        )
    )

    assert preview["status"] == "ok"
    assert preview["records_found"] == 3
    assert preview["preview_truncated"] is False
    assert [row["symbol"] for row in preview["records"]] == ["BTC", "SOL", "HYPE"]


def test_internal_symbols_are_optional(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _FakeWebSocket(
        [{"channel": "allMids", "data": {"mids": {"@107": "40.75", "HYPE": "40.8"}}}]
    )

    from backend.core.connectors.sources import hyperliquid_market_data as hyperliquid_mod

    monkeypatch.setattr(hyperliquid_mod.websockets, "connect", lambda *_args, **_kwargs: fake)
    source = HyperliquidMarketDataSource(
        credentials={},
        config={
            "symbols": ["@107", "HYPE"],
            "include_internal_symbols": True,
            "capture_seconds": 2,
            "max_records_per_sync": 2,
        },
    )
    stream = source.streams()[0]

    async def _collect() -> list[dict[str, Any]]:
        return [record.data async for record in stream.read_records(sync_mode=SyncMode.INCREMENTAL)]

    rows = asyncio.run(_collect())

    assert [row["symbol"] for row in rows] == ["@107", "HYPE"]
