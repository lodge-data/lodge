"""Shared helpers for Hacker News connector unit tests."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest

from backend.core.connectors.sources import hackernews as hackernews_module


def story(
    *,
    item_id: int = 1,
    title: str = "Hello",
    score: int = 100,
    by: str = "tester",
    time: int = 1716000000,
    type_: str = "story",
    url: str | None = "https://example.com/post",
    descendants: int | None = 5,
    text: str | None = None,
    kids: list[int] | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "id": item_id,
        "type": type_,
        "by": by,
        "time": time,
        "title": title,
        "score": score,
    }
    if url is not None:
        body["url"] = url
    if descendants is not None:
        body["descendants"] = descendants
    if text is not None:
        body["text"] = text
    if kids is not None:
        body["kids"] = kids
    return body


def async_collect(agen) -> list[Any]:
    async def runner() -> list[Any]:
        out = []
        async for record in agen:
            out.append(record)
        return out

    return asyncio.run(runner())


def patch_clients(monkeypatch: pytest.MonkeyPatch, handler) -> None:
    """Route both ``httpx.Client`` and ``httpx.AsyncClient`` through ``handler``.

    Capture the real ``__init__`` first to avoid infinite recursion when
    the source constructs its own client.
    """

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


def routing_handler(routes: dict[str, Any]):
    """Build a handler that maps URL paths to JSON-encodable bodies.

    Each route value is either:
    - a JSON-encodable Python object encoded and returned with 200
    - an httpx.Response returned verbatim
    - a callable(request) invoked
    """

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path not in routes:
            return httpx.Response(404, content=b"")
        spec = routes[path]
        if isinstance(spec, httpx.Response):
            return spec
        if callable(spec):
            return spec(request)
        return httpx.Response(200, content=json.dumps(spec).encode("utf-8"))

    return handler


def http_status_error(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", f"{hackernews_module._HN_BASE}/maxitem.json")
    response = httpx.Response(status, request=request)
    return httpx.HTTPStatusError("boom", request=request, response=response)
