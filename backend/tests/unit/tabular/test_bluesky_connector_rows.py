"""Tests for Bluesky connector feed item row helpers."""

from __future__ import annotations

from typing import Any

import pytest

from backend.core.connectors.sources.bluesky import (
    _extract_embed,
    _extract_reply_refs,
    _row_from_feed_item,
)
from backend.tests.unit.pipelines.bluesky_connector_test_helpers import feed_item

pytestmark = pytest.mark.unit


def test_extract_reply_refs_pulls_root_and_parent_uris() -> None:
    reply = {
        "root": {"uri": "at://did/post/root"},
        "parent": {"uri": "at://did/post/parent"},
    }

    assert _extract_reply_refs(reply) == ("at://did/post/root", "at://did/post/parent")


def test_extract_reply_refs_returns_nones_for_non_reply() -> None:
    assert _extract_reply_refs(None) == (None, None)
    assert _extract_reply_refs({}) == (None, None)


def test_extract_embed_pulls_external_url() -> None:
    embed = {
        "$type": "app.bsky.embed.external#view",
        "external": {"uri": "https://example.com/article"},
    }

    assert _extract_embed(embed) == (
        "app.bsky.embed.external#view",
        "https://example.com/article",
    )


def test_extract_embed_handles_images_without_external_url() -> None:
    embed = {"$type": "app.bsky.embed.images#view", "images": [{"alt": "pic"}]}

    assert _extract_embed(embed) == ("app.bsky.embed.images#view", None)


def test_row_from_feed_item_populates_expected_columns() -> None:
    item = feed_item(text="hi", langs=["en", "es"], embed_type="app.bsky.embed.images#view")

    row = _row_from_feed_item(handle="bsky.app", item=item, synced_at="2026-05-19T12:00:00+00:00")

    assert row is not None
    assert row["handle"] == "bsky.app"
    assert row["post_uri"] == "at://did:plc:abc/app.bsky.feed.post/1"
    assert row["text"] == "hi"
    assert row["author_did"] == "did:plc:abc"
    assert row["like_count"] == 42
    assert row["langs"] == "en, es"
    assert row["embed_type"] == "app.bsky.embed.images#view"
    assert row["synced_at"] == "2026-05-19T12:00:00+00:00"


def test_row_from_feed_item_returns_none_for_repost_card_without_post() -> None:
    item: dict[str, Any] = {"reason": {"$type": "app.bsky.feed.defs#reasonRepost"}}

    assert (
        _row_from_feed_item(handle="bsky.app", item=item, synced_at="2026-05-19T12:00:00+00:00")
        is None
    )
