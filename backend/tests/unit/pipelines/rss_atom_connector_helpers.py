"""Tests for the rss_atom connector source."""

# ruff: noqa: F401

from __future__ import annotations

import asyncio
import socket
import time
import uuid
from typing import Any, Optional

import httpx
import pytest

from backend.core.connectors.sources import rss_atom as rss_atom_module
from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.connectors.sources.rss_atom import (
    RSSAtomConfigError,
    RSSAtomEntriesStream,
    RSSAtomSource,
    _build_entry_id,
    _extract_enclosure,
    _extract_tags,
    _is_safe_feed_url,
    _row_from_entry,
    _strip_url_credentials,
    _struct_time_to_iso,
)

# feedparser 6.x warns whenever it parses an entry that lacks an
# explicit <updated> element, even when we never read updated_parsed.
# Our row builder already gates on entry.updated before reading the
# parsed form, so the fallback removal won't affect us. Silence the
# noise to keep the test output focused on real failures.
pytestmark = [
    pytest.mark.unit,
    pytest.mark.filterwarnings("ignore::DeprecationWarning:feedparser.util"),
]


@pytest.fixture(autouse=True)
def _fake_public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    """Resolve every test hostname to a public address.

    The SSRF guard calls ``socket.getaddrinfo`` before issuing the
    actual HTTP request. ``example.com`` subdomains used by these tests
    are NXDOMAIN, so without this patch every fetch path would be
    rejected at the DNS step and never exercise the mocked transport.
    The SSRF-specific tests below override the resolver directly to
    cover the private-IP rejection paths.
    """

    def _fake(host: str, *args: Any, **kwargs: Any) -> list[Any]:
        return [(socket.AF_INET, 0, 0, "", ("93.184.216.34", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", _fake)


# -----------------------------------------------------------------------------
# Fixture helpers
# -----------------------------------------------------------------------------


def _atom_feed(entries_xml: str, *, title: str = "Lodge Test Feed") -> bytes:
    """Build a minimal Atom 1.0 feed body for parsing tests."""

    return (
        f"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>{title}</title>
  <link href="https://example.com/" />
  <id>urn:lodge:test:feed</id>
  <updated>2026-05-19T00:00:00Z</updated>
  {entries_xml}
</feed>"""
    ).encode("utf-8")


def _atom_entry(
    *,
    entry_id: str = "urn:lodge:test:entry:1",
    title: str = "Hello",
    link: str = "https://example.com/post-1",
    published: str = "2026-05-19T10:00:00Z",
    summary: str = "A summary",
    content: Optional[str] = "<p>Body</p>",
    author: Optional[str] = "Test Author",
) -> str:
    parts = [
        "  <entry>",
        f"    <id>{entry_id}</id>" if entry_id else "",
        f"    <title>{title}</title>" if title else "",
        f'    <link href="{link}" />' if link else "",
        f"    <published>{published}</published>" if published else "",
        f"    <summary>{summary}</summary>" if summary else "",
        f'    <content type="html">{content}</content>' if content else "",
        f"    <author><name>{author}</name></author>" if author else "",
        "  </entry>",
    ]
    return "\n".join(p for p in parts if p)


def _rss_feed(items_xml: str, *, title: str = "RSS Test Feed") -> bytes:
    return (
        f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>{title}</title>
    <link>https://example.com/</link>
    <description>Test channel</description>
    {items_xml}
  </channel>
</rss>"""
    ).encode("utf-8")


def _rss_item(
    *,
    guid: Optional[str] = "https://example.com/post-1",
    title: str = "RSS Hello",
    link: str = "https://example.com/post-1",
    pub_date: str = "Tue, 19 May 2026 10:00:00 GMT",
) -> str:
    parts = [
        "    <item>",
        f"      <guid>{guid}</guid>" if guid else "",
        f"      <title>{title}</title>" if title else "",
        f"      <link>{link}</link>" if link else "",
        f"      <pubDate>{pub_date}</pubDate>" if pub_date else "",
        "    </item>",
    ]
    return "\n".join(p for p in parts if p)


def _config(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "seed_mode": "list",
        "feed_urls": ["https://example.com/feed.xml"],
        "initial_lookback_days": 3650,
    }
    base.update(overrides)
    return base


def _async_collect(agen) -> list[Any]:
    async def runner() -> list[Any]:
        out = []
        async for record in agen:
            out.append(record)
        return out

    return asyncio.run(runner())


def _patch_async_client(monkeypatch: pytest.MonkeyPatch, responses: dict[str, Any]) -> None:
    """Route AsyncClient GETs to a deterministic per-URL handler."""

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        match = responses.get(url)
        if match is None:
            return httpx.Response(404, content=b"")
        if callable(match):
            return match(request)
        return httpx.Response(200, content=match)

    transport = httpx.MockTransport(handler)
    real_init = httpx.AsyncClient.__init__

    def _patched_init(self: httpx.AsyncClient, *args: Any, **kwargs: Any) -> None:
        kwargs["transport"] = transport
        real_init(self, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "__init__", _patched_init)


__all__ = [name for name in globals() if not name.startswith("__")]
