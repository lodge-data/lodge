"""Security regressions for Firecrawl crawl behavior."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest

from backend.core.connectors.sources.firecrawl import FirecrawlSource

pytestmark = pytest.mark.unit


def _creds() -> dict[str, Any]:
    return {"api_key": "fc-test-key"}


def _crawl_config(**overrides: Any) -> dict[str, Any]:
    config: dict[str, Any] = {
        "operation": "crawl",
        "seed_mode": "list",
        "seed_items": ["https://example.com"],
        "crawl_max_wait_seconds": 30,
        "crawl_poll_interval_seconds": 1,
    }
    config.update(overrides)
    return config


def _patch_async_client(monkeypatch: pytest.MonkeyPatch, handler: Any) -> None:
    real = httpx.AsyncClient
    transport = httpx.MockTransport(handler)

    def factory(*args: Any, **kwargs: Any) -> Any:
        kwargs["transport"] = transport
        return real(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", factory)


@pytest.mark.asyncio
async def test_crawl_follows_same_origin_pagination_url(monkeypatch: pytest.MonkeyPatch) -> None:
    source = FirecrawlSource(
        credentials=_creds(),
        config=_crawl_config(api_base_url="https://firecrawl.example"),
    )

    async def _noop_sleep(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr(asyncio, "sleep", _noop_sleep)

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST" and req.url.path == "/v1/crawl":
            return httpx.Response(200, json={"success": True, "id": "crawljob-paged"})
        if req.method == "GET" and str(req.url).endswith("skip=1"):
            return httpx.Response(
                200,
                json={
                    "status": "completed",
                    "completed": 2,
                    "data": [
                        {
                            "markdown": "# p2",
                            "metadata": {
                                "sourceURL": "https://example.com/b",
                                "title": "b",
                                "statusCode": 200,
                            },
                        }
                    ],
                },
            )
        if req.method == "GET" and req.url.path.startswith("/v1/crawl/"):
            return httpx.Response(
                200,
                json={
                    "status": "completed",
                    "completed": 1,
                    "data": [
                        {
                            "markdown": "# p1",
                            "metadata": {
                                "sourceURL": "https://example.com/a",
                                "title": "a",
                                "statusCode": 200,
                            },
                        }
                    ],
                    "next": "https://firecrawl.example/v1/crawl/crawljob-paged?skip=1",
                },
            )
        raise AssertionError(f"unexpected request {req.method} {req.url}")

    _patch_async_client(monkeypatch, handler)
    stream = source.streams()[0]
    rows = [record.data async for record in stream.read_records(sync_mode=None, stream_state=None)]

    assert [row["url"] for row in rows] == [
        "https://example.com/a",
        "https://example.com/b",
    ]
    assert all(row["status"] == "ok" for row in rows)


@pytest.mark.asyncio
async def test_crawl_rejects_cross_origin_pagination_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = FirecrawlSource(
        credentials=_creds(),
        config=_crawl_config(api_base_url="https://firecrawl.example"),
    )

    async def _noop_sleep(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr(asyncio, "sleep", _noop_sleep)
    seen_hosts: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen_hosts.append(req.url.host or "")
        if req.method == "POST" and req.url.path == "/v1/crawl":
            return httpx.Response(200, json={"success": True, "id": "crawljob-external-next"})
        if req.method == "GET" and req.url.path.startswith("/v1/crawl/"):
            return httpx.Response(
                200,
                json={
                    "status": "completed",
                    "completed": 1,
                    "data": [
                        {
                            "markdown": "# p1",
                            "metadata": {
                                "sourceURL": "https://example.com/a",
                                "title": "a",
                                "statusCode": 200,
                            },
                        }
                    ],
                    "next": "https://attacker.example/leak",
                },
            )
        raise AssertionError(f"unexpected request {req.method} {req.url}")

    _patch_async_client(monkeypatch, handler)
    stream = source.streams()[0]
    rows = [record.data async for record in stream.read_records(sync_mode=None, stream_state=None)]

    assert "attacker.example" not in seen_hosts
    assert rows[0]["url"] == "https://example.com/a"
    partial = next(row for row in rows if row["status"] == "partial")
    assert partial["crawl_id"] == "crawljob-external-next"
    assert "outside configured Firecrawl origin" in partial["error"]
