"""Shared helpers for FRED connector unit tests."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx
import pytest

from backend.core.connectors.sources import fred as fred_module


def _metadata(
    *,
    series_id: str = "GDP",
    title: str = "Gross Domestic Product",
    units: str = "Billions of Dollars",
    frequency: str = "Quarterly",
) -> dict[str, Any]:
    return {
        "seriess": [
            {
                "id": series_id,
                "title": title,
                "units": units,
                "frequency": frequency,
                "seasonal_adjustment": "Seasonally Adjusted Annual Rate",
            }
        ]
    }


def _observations(*, points: list[tuple[str, str]]) -> dict[str, Any]:
    return {
        "realtime_start": "2026-05-19",
        "realtime_end": "2026-05-19",
        "observations": [
            {
                "realtime_start": "2026-05-19",
                "realtime_end": "2026-05-19",
                "date": date,
                "value": value,
            }
            for date, value in points
        ],
    }


def _config(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {"series_ids": ["GDP"]}
    base.update(overrides)
    return base


def _async_collect(agen: AsyncIterator[Any]) -> list[Any]:
    async def runner() -> list[Any]:
        out = []
        async for record in agen:
            out.append(record)
        return out

    return asyncio.run(runner())


def _patch_clients(
    monkeypatch: pytest.MonkeyPatch,
    handler: Callable[[httpx.Request], httpx.Response],
) -> None:
    transport_sync = httpx.MockTransport(handler)
    transport_async = httpx.MockTransport(handler)
    real_sync = httpx.Client.__init__
    real_async = httpx.AsyncClient.__init__

    def _sync_init(self: httpx.Client, *args: Any, **kwargs: Any) -> None:
        kwargs["transport"] = transport_sync
        real_sync(self, *args, **kwargs)

    def _async_init(self: httpx.AsyncClient, *args: Any, **kwargs: Any) -> None:
        kwargs["transport"] = transport_async
        real_async(self, *args, **kwargs)

    monkeypatch.setattr(httpx.Client, "__init__", _sync_init)
    monkeypatch.setattr(httpx.AsyncClient, "__init__", _async_init)


def _routing_handler(routes: dict[str, Any]) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        spec = routes.get(path)
        if spec is None:
            return httpx.Response(404, content=b"")
        if isinstance(spec, httpx.Response):
            return spec
        if callable(spec):
            return spec(request)
        return httpx.Response(200, content=json.dumps(spec).encode("utf-8"))

    return handler


def _http_status_error(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", f"{fred_module._FRED_BASE}/series")
    response = httpx.Response(status, request=request)
    return httpx.HTTPStatusError("boom", request=request, response=response)
