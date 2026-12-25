"""The RSS / Atom connector reads a hostile feed's body within its size cap."""

from __future__ import annotations

import socket
from typing import Any

import httpx
import pytest

from backend.core.connectors.sources.rss_atom import RSSAtomSource
from backend.core.connectors.sources.rss_atom import source as rss_source_module
from backend.tests.support.decompression_bomb import (
    PEAK_BUDGET_BYTES,
    async_traced_peak,
    bomb_response,
    traced_peak,
)

pytestmark = pytest.mark.unit

_FEED_URL = "https://example.com/feed.xml"
#: Small enough that a bounded read of it stays far under the peak budget.
_TEST_FEED_LIMIT = 1024 * 1024


@pytest.fixture(autouse=True)
def _fake_public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    def _fake(host: str, *args: Any, **kwargs: Any) -> list[Any]:
        return [(socket.AF_INET, 0, 0, "", ("93.184.216.34", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", _fake)


@pytest.fixture(autouse=True)
def _small_feed_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rss_source_module, "_MAX_FEED_BODY_BYTES", _TEST_FEED_LIMIT)


def _source() -> RSSAtomSource:
    return RSSAtomSource(
        credentials={},
        config={"seed_mode": "list", "feed_urls": [_FEED_URL], "initial_lookback_days": 30},
    )


def _route_sync_transports(monkeypatch: pytest.MonkeyPatch, handler: Any) -> None:
    """Serve every sync httpx connection from ``handler``, under any wrapping transport."""
    import lodge_egress

    def _transport(*args: Any, **kwargs: Any) -> httpx.MockTransport:
        return httpx.MockTransport(handler)

    monkeypatch.setattr(httpx, "HTTPTransport", _transport)
    monkeypatch.setattr(httpx._client, "HTTPTransport", _transport)
    monkeypatch.setattr(lodge_egress, "GuardedTransport", _transport)


def test_check_connection_refuses_a_gzip_bomb_within_the_feed_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _route_sync_transports(monkeypatch, lambda request: bomb_response(request, asynchronous=False))
    source = _source()

    outcome, peak = traced_peak(source.check_connection)

    assert outcome == (
        False,
        f"Feed at {_FEED_URL} is over the {_TEST_FEED_LIMIT}-byte limit.",
    )
    assert peak < PEAK_BUDGET_BYTES, f"peak {peak} bytes"


async def test_feed_fetch_skips_a_gzip_bomb_within_the_feed_limit() -> None:
    source = _source()
    transport = httpx.MockTransport(lambda request: bomb_response(request, asynchronous=True))

    async def fetch() -> bytes | None:
        async with httpx.AsyncClient(transport=transport) as client:
            return await source._fetch_feed_bytes(client, _FEED_URL)

    outcome, peak = await async_traced_peak(fetch)

    assert outcome is None
    assert peak < PEAK_BUDGET_BYTES, f"peak {peak} bytes"
    [skipped] = list(source.skipped_items)
    assert skipped.reason == (
        f"The feed is over the {_TEST_FEED_LIMIT}-byte limit. "
        "Use a smaller feed, or remove it from this connection's feeds."
    )


async def test_feed_fetch_returns_a_feed_exactly_at_the_limit() -> None:
    source = _source()
    body = b"x" * _TEST_FEED_LIMIT
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=body))

    async with httpx.AsyncClient(transport=transport) as client:
        content = await source._fetch_feed_bytes(client, _FEED_URL)

    assert content == body
    assert list(source.skipped_items) == []


async def test_feed_fetch_skips_a_feed_whose_body_read_fails() -> None:
    source = _source()

    async def broken_body() -> Any:
        yield b"<rss"
        raise httpx.ReadError("connection reset")

    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=broken_body()))

    async with httpx.AsyncClient(transport=transport) as client:
        content = await source._fetch_feed_bytes(client, _FEED_URL)

    assert content is None
    [skipped] = list(source.skipped_items)
    assert skipped.reason.startswith("Lodge could not reach the site (ReadError).")
