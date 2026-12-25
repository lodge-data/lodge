"""Shared helpers for tests that skip one missing configured item."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import httpx
import pytest

Handler = Callable[[httpx.Request], httpx.Response]

#: A Retry-After longer than the retry helper will wait, so a 429 comes
#: straight back to the caller instead of sleeping through retries.
NO_RETRY_429_HEADERS = {"Retry-After": "600"}


def patch_httpx(monkeypatch: pytest.MonkeyPatch, handler: Handler) -> None:
    """Route every httpx client, sync and async, to ``handler``."""
    transport = httpx.MockTransport(handler)
    real_sync = httpx.Client.__init__
    real_async = httpx.AsyncClient.__init__

    def sync_init(self: httpx.Client, *args: Any, **kwargs: Any) -> None:
        kwargs["transport"] = transport
        real_sync(self, *args, **kwargs)

    def async_init(self: httpx.AsyncClient, *args: Any, **kwargs: Any) -> None:
        kwargs["transport"] = transport
        real_async(self, *args, **kwargs)

    monkeypatch.setattr(httpx.Client, "__init__", sync_init)
    monkeypatch.setattr(httpx.AsyncClient, "__init__", async_init)


def collect(agen: Any) -> list[Any]:
    async def runner() -> list[Any]:
        return [record async for record in agen]

    return asyncio.run(runner())


def read_all_streams(source: Any) -> list[Any]:
    """Read every stream of ``source`` in order, the way a sync does."""
    from backend.core.connectors.sources.base import SyncMode

    records: list[Any] = []
    for stream in source.streams():
        records.extend(collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None)))
    return records
