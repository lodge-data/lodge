"""Tests for Bluesky connector connection checks and stream iteration."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import httpx
import pytest

from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.bluesky import BlueskyConfigError, BlueskySource
from backend.tests.unit.pipelines.bluesky_connector_test_helpers import (
    async_collect,
    config,
    feed_item,
    feed_response,
    patch_clients,
)

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _fixed_feed_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 5, 20, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr("backend.core.connectors.sources.bluesky.stream.datetime", FixedDatetime)


def test_check_connection_succeeds_when_handle_resolves(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(feed_response([])).encode())

    patch_clients(monkeypatch, handler)
    source = BlueskySource(credentials={}, config=config())
    ok, reason = source.check_connection()

    assert ok is True
    assert reason is None


def test_check_connection_reports_invalid_handle(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(400, content=b'{"error":"InvalidRequest"}')

    patch_clients(monkeypatch, handler)
    source = BlueskySource(credentials={}, config={"handles": ["bsky.app"]})
    ok, reason = source.check_connection()

    assert ok is False
    assert reason is not None and "bsky.app" in reason


@pytest.mark.parametrize(("status", "match"), [(429, "rate-limited"), (500, "HTTP 500")])
def test_check_connection_reports_http_failures(
    monkeypatch: pytest.MonkeyPatch, status: int, match: str
) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(status, content=b"")

    patch_clients(monkeypatch, handler)
    source = BlueskySource(credentials={}, config=config())
    ok, reason = source.check_connection()

    assert ok is False
    assert reason is not None and match in reason


def test_stream_emits_one_row_per_post(monkeypatch: pytest.MonkeyPatch) -> None:
    items = [
        feed_item(uri="at://post/1", text="One", indexed_at="2026-05-19T10:00:00Z"),
        feed_item(uri="at://post/2", text="Two", indexed_at="2026-05-19T09:00:00Z"),
    ]

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(feed_response(items)).encode())

    patch_clients(monkeypatch, handler)
    source = BlueskySource(credentials={}, config=config())
    stream = source.streams()[0]
    records = async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))

    assert [r.data["post_uri"] for r in records] == ["at://post/1", "at://post/2"]
    assert all(r.data["handle"] == "bsky.app" for r in records)


def test_stream_stops_at_prior_cursor(monkeypatch: pytest.MonkeyPatch) -> None:
    items = [
        feed_item(uri="at://post/new", indexed_at="2026-05-19T12:00:00Z"),
        feed_item(uri="at://post/seen", indexed_at="2026-05-19T10:00:00Z"),
        feed_item(uri="at://post/old", indexed_at="2026-05-19T08:00:00Z"),
    ]

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(feed_response(items)).encode())

    patch_clients(monkeypatch, handler)
    source = BlueskySource(credentials={}, config=config())
    stream = source.streams()[0]
    state = {"latest_indexed_at": "2026-05-19T10:00:00Z"}
    records = async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=state))

    assert [r.data["post_uri"] for r in records] == ["at://post/new"]


def test_first_sync_skips_posts_outside_lookback_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    items = [
        feed_item(uri="at://post/recent", indexed_at="2099-12-31T23:59:00Z"),
        feed_item(uri="at://post/ancient", indexed_at="2000-01-01T00:00:00Z"),
    ]

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(feed_response(items)).encode())

    patch_clients(monkeypatch, handler)
    source = BlueskySource(credentials={}, config=config(initial_lookback_days=30))
    stream = source.streams()[0]
    records = async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))

    assert [r.data["post_uri"] for r in records] == ["at://post/recent"]


def test_stream_respects_max_posts_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    items = [
        feed_item(uri=f"at://post/{i}", indexed_at=f"2026-05-{19 - i:02d}T10:00:00Z")
        for i in range(10)
    ]

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(feed_response(items)).encode())

    patch_clients(monkeypatch, handler)
    source = BlueskySource(
        credentials={},
        config=config(max_posts_per_handle_per_sync=3),
    )
    stream = source.streams()[0]
    records = async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))

    assert len(records) == 3


def test_stream_paginates_to_collect_more_than_one_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page1 = feed_response(
        [
            feed_item(uri=f"at://post/p1-{i}", indexed_at=f"2026-05-{19 - i:02d}T10:00:00Z")
            for i in range(2)
        ],
        cursor="page2",
    )
    page2 = feed_response(
        [
            feed_item(uri=f"at://post/p2-{i}", indexed_at=f"2026-05-{17 - i:02d}T10:00:00Z")
            for i in range(2)
        ],
    )

    call_count = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        call_count["n"] += 1
        if request.url.params.get("cursor") == "page2":
            return httpx.Response(200, content=json.dumps(page2).encode())
        return httpx.Response(200, content=json.dumps(page1).encode())

    patch_clients(monkeypatch, handler)
    source = BlueskySource(
        credentials={},
        config=config(max_posts_per_handle_per_sync=4, initial_lookback_days=3650),
    )
    stream = source.streams()[0]
    records = async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))

    assert len(records) == 4
    assert call_count["n"] == 2
    assert {r.data["post_uri"] for r in records} == {
        "at://post/p1-0",
        "at://post/p1-1",
        "at://post/p2-0",
        "at://post/p2-1",
    }


def test_stream_fails_when_the_only_handle_has_no_profile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400, content=b'{"error":"InvalidRequest","message":"Profile not found"}'
        )

    patch_clients(monkeypatch, handler)
    source = BlueskySource(credentials={}, config={"handles": ["nope.bsky.test"]})
    stream = source.streams()[0]
    with pytest.raises(BlueskyConfigError, match="nope.bsky.test"):
        async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))


def test_get_updated_state_advances_per_handle_cursor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    items = [feed_item(uri="at://post/1", indexed_at="2026-05-19T10:00:00Z")]

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(feed_response(items)).encode())

    patch_clients(monkeypatch, handler)
    source = BlueskySource(credentials={}, config=config())
    stream = source.streams()[0]
    records = async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))

    new_state = stream.get_updated_state(None, records[-1].data)
    assert new_state == {"latest_indexed_at": "2026-05-19T10:00:00Z"}
