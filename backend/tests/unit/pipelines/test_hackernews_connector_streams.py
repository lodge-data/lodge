"""Stream iteration tests for the Hacker News connector."""

from __future__ import annotations

import json

import httpx
import pytest

from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.hackernews import HackerNewsSource
from backend.tests.unit.pipelines.hackernews_connector_test_helpers import (
    async_collect,
    patch_clients,
    routing_handler,
    story,
)

pytestmark = pytest.mark.unit

# -----------------------------------------------------------------------------
# Stream iteration
# -----------------------------------------------------------------------------


def test_stream_yields_one_record_per_item_with_rank(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    routes = {
        "/v0/topstories.json": [101, 102, 103],
        "/v0/item/101.json": story(item_id=101, title="One"),
        "/v0/item/102.json": story(item_id=102, title="Two"),
        "/v0/item/103.json": story(item_id=103, title="Three"),
    }
    patch_clients(monkeypatch, routing_handler(routes))

    source = HackerNewsSource(credentials={}, config={"streams": ["topstories"]})
    stream = source.streams()[0]
    records = async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))

    assert [r.data["item_id"] for r in records] == [101, 102, 103]
    assert [r.data["rank"] for r in records] == [1, 2, 3]
    assert all(r.data["stream"] == "topstories" for r in records)


def test_stream_respects_max_items_per_stream_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    item_ids = list(range(200, 210))
    routes = {"/v0/topstories.json": item_ids}
    for i in item_ids:
        routes[f"/v0/item/{i}.json"] = story(item_id=i, title=f"i{i}")
    patch_clients(monkeypatch, routing_handler(routes))

    source = HackerNewsSource(
        credentials={},
        config={"streams": ["topstories"], "max_items_per_stream": 3},
    )
    stream = source.streams()[0]
    records = async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))

    assert len(records) == 3
    assert [r.data["item_id"] for r in records] == [200, 201, 202]


def test_stream_skips_null_item_responses(monkeypatch: pytest.MonkeyPatch) -> None:
    routes = {
        "/v0/topstories.json": [301, 302, 303],
        "/v0/item/301.json": story(item_id=301),
        "/v0/item/302.json": "null",  # HN returns null for deleted items
        "/v0/item/303.json": story(item_id=303),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body = routes.get(path)
        if body is None:
            return httpx.Response(404, content=b"")
        if isinstance(body, str):
            return httpx.Response(200, content=body.encode("utf-8"))
        return httpx.Response(200, content=json.dumps(body).encode("utf-8"))

    patch_clients(monkeypatch, handler)

    source = HackerNewsSource(credentials={}, config={"streams": ["topstories"]})
    stream = source.streams()[0]
    records = async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))

    assert [r.data["item_id"] for r in records] == [301, 303]


def test_stream_returns_silently_when_list_endpoint_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, content=b"down")

    patch_clients(monkeypatch, handler)
    source = HackerNewsSource(credentials={}, config={"streams": ["topstories"]})
    stream = source.streams()[0]
    records = async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))

    assert records == []


def test_stream_returns_silently_when_list_response_is_non_array(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    routes = {"/v0/topstories.json": {"error": "wrong shape"}}
    patch_clients(monkeypatch, routing_handler(routes))

    source = HackerNewsSource(credentials={}, config={"streams": ["topstories"]})
    stream = source.streams()[0]
    records = async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))

    assert records == []


def test_stream_appends_to_shared_source_accumulator(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Both streams must populate the same accumulator so finalize_sync
    can commit one DataTable for the whole sync.
    """

    routes = {
        "/v0/topstories.json": [1],
        "/v0/newstories.json": [2],
        "/v0/item/1.json": story(item_id=1, title="top"),
        "/v0/item/2.json": story(item_id=2, title="new"),
    }
    patch_clients(monkeypatch, routing_handler(routes))

    source = HackerNewsSource(credentials={}, config={"streams": ["topstories", "newstories"]})

    for stream in source.streams():
        async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))

    assert len(source._accumulator) == 2
    streams_in_accumulator = {row["stream"] for row in source._accumulator}
    assert streams_in_accumulator == {"topstories", "newstories"}


def test_stream_skips_non_positive_item_ids(monkeypatch: pytest.MonkeyPatch) -> None:
    """HN list endpoints sometimes return null or 0 entries for deleted
    items in the ranking position. Filter to positive ints only.
    """

    routes = {
        "/v0/topstories.json": [101, None, 0, -5, 102],
        "/v0/item/101.json": story(item_id=101),
        "/v0/item/102.json": story(item_id=102),
    }
    patch_clients(monkeypatch, routing_handler(routes))

    source = HackerNewsSource(credentials={}, config={"streams": ["topstories"]})
    stream = source.streams()[0]
    records = async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))

    assert [r.data["item_id"] for r in records] == [101, 102]
