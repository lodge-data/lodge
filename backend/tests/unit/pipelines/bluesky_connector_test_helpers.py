from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest


def feed_item(
    *,
    uri: str = "at://did:plc:abc/app.bsky.feed.post/1",
    text: str = "Hello, world",
    created_at: str = "2026-05-19T10:00:00Z",
    indexed_at: str = "2026-05-19T10:00:05Z",
    handle: str = "bsky.app",
    likes: int = 42,
    reposts: int = 5,
    replies: int = 3,
    quotes: int = 1,
    reply_root: str | None = None,
    reply_parent: str | None = None,
    embed_type: str | None = None,
    embed_external: str | None = None,
    langs: list[str] | None = None,
) -> dict[str, Any]:
    record: dict[str, Any] = {"text": text, "createdAt": created_at, "$type": "app.bsky.feed.post"}
    if reply_root or reply_parent:
        record["reply"] = {
            "root": {"uri": reply_root} if reply_root else {},
            "parent": {"uri": reply_parent} if reply_parent else {},
        }
    if langs is not None:
        record["langs"] = langs
    post: dict[str, Any] = {
        "uri": uri,
        "cid": "bafy-cid-1",
        "author": {
            "did": "did:plc:abc",
            "handle": handle,
            "displayName": "Test User",
        },
        "record": record,
        "indexedAt": indexed_at,
        "likeCount": likes,
        "repostCount": reposts,
        "replyCount": replies,
        "quoteCount": quotes,
    }
    if embed_type:
        embed: dict[str, Any] = {"$type": embed_type}
        if embed_external:
            embed["external"] = {"uri": embed_external}
        post["embed"] = embed
    return {"post": post}


def config(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {"handles": ["bsky.app"]}
    base.update(overrides)
    return base


def async_collect(agen) -> list[Any]:
    async def runner() -> list[Any]:
        return [r async for r in agen]

    return asyncio.run(runner())


def patch_clients(monkeypatch: pytest.MonkeyPatch, handler) -> None:
    transport_sync = httpx.MockTransport(handler)
    transport_async = httpx.MockTransport(handler)
    real_sync = httpx.Client.__init__
    real_async = httpx.AsyncClient.__init__

    def sync_init(self: httpx.Client, *args: Any, **kwargs: Any) -> None:
        kwargs["transport"] = transport_sync
        real_sync(self, *args, **kwargs)

    def async_init(self: httpx.AsyncClient, *args: Any, **kwargs: Any) -> None:
        kwargs["transport"] = transport_async
        real_async(self, *args, **kwargs)

    monkeypatch.setattr(httpx.Client, "__init__", sync_init)
    monkeypatch.setattr(httpx.AsyncClient, "__init__", async_init)


def feed_response(items: list[dict[str, Any]], *, cursor: str | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {"feed": items}
    if cursor:
        body["cursor"] = cursor
    return body
