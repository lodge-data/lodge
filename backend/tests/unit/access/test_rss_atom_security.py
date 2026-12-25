"""Security regression tests for the RSS / Atom connector."""

from __future__ import annotations

import asyncio
import socket
from typing import Any

import httpx
import pytest

from backend.core.connectors.sources.rss_atom import RSSAtomSource

pytestmark = pytest.mark.unit


def _config(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "seed_mode": "list",
        "feed_urls": ["https://example.com/feed.xml"],
    }
    base.update(overrides)
    return base


def _fake_dns(host: str, *args: Any, **kwargs: Any) -> list[Any]:
    if host == "169.254.169.254":
        return [(socket.AF_INET, 0, 0, "", ("169.254.169.254", 0))]
    return [(socket.AF_INET, 0, 0, "", ("93.184.216.34", 0))]


@pytest.mark.parametrize("status", [401, 403, 429, 500])
def test_check_connection_redacts_embedded_url_credentials(
    monkeypatch: pytest.MonkeyPatch,
    status: int,
) -> None:
    source = RSSAtomSource(
        credentials={},
        config=_config(feed_urls=["https://user:pass@example.com/feed.xml"]),
    )
    transport = httpx.MockTransport(lambda request: httpx.Response(status, content=b""))
    real_init = httpx.Client.__init__

    def _patched_init(self: httpx.Client, *args: Any, **kwargs: Any) -> None:
        kwargs["transport"] = transport
        real_init(self, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", _fake_dns)
    monkeypatch.setattr(httpx.Client, "__init__", _patched_init)

    ok, reason = source.check_connection()

    assert ok is False
    assert reason is not None
    assert "user:pass" not in reason
    assert "https://example.com/feed.xml" in reason


def test_fetch_feed_revalidates_redirect_target_before_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = RSSAtomSource(credentials={}, config=_config())
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        if str(request.url) == "https://example.com/feed.xml":
            return httpx.Response(
                302,
                headers={"location": "http://169.254.169.254/latest/meta-data/"},
            )
        raise AssertionError("unsafe redirect target must not be fetched")

    monkeypatch.setattr(socket, "getaddrinfo", _fake_dns)

    async def run() -> bytes | None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await source._fetch_feed_bytes(client, "https://example.com/feed.xml")

    body = asyncio.run(run())

    assert body is None
    assert requested == ["https://example.com/feed.xml"]
