"""Tests for the Reddit connector source."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest

from backend.core.connectors.sources import reddit as reddit_module
from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.reddit import (
    RedditConfigError,
    RedditSource,
    RedditSubredditStream,
    _is_valid_subreddit,
    _row_from_post,
    _unix_to_iso,
)
from backend.core.connectors.sources.registry import SourceRegistry

pytestmark = pytest.mark.unit


def _post(
    *,
    post_id: str = "abc123",
    title: str = "Hello",
    score: int = 100,
    over_18: bool = False,
    is_self: bool = True,
    created_utc: int = 1716000000,
) -> dict[str, Any]:
    return {
        "id": post_id,
        "title": title,
        "author": "tester",
        "subreddit": "programming",
        "created_utc": created_utc,
        "score": score,
        "upvote_ratio": 0.95,
        "num_comments": 42,
        "permalink": f"/r/programming/comments/{post_id}/hello/",
        "url": f"https://www.reddit.com/r/programming/comments/{post_id}/hello/",
        "selftext": "body" if is_self else "",
        "is_self": is_self,
        "over_18": over_18,
        "stickied": False,
        "spoiler": False,
        "domain": "self.programming" if is_self else "example.com",
        "link_flair_text": None,
    }


def _listing(posts: list[dict[str, Any]], *, after: str | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {
        "kind": "Listing",
        "data": {
            "children": [{"kind": "t3", "data": p} for p in posts],
            "after": after,
        },
    }
    return body


def _config(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {"subreddits": ["programming"]}
    base.update(overrides)
    return base


def _async_collect(agen) -> list[Any]:
    async def runner() -> list[Any]:
        return [r async for r in agen]

    return asyncio.run(runner())


def _patch_clients(monkeypatch: pytest.MonkeyPatch, handler) -> None:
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


# -----------------------------------------------------------------------------
# Registry + spec
# -----------------------------------------------------------------------------


def test_reddit_is_registered() -> None:
    assert SourceRegistry.get("reddit") is RedditSource


def test_spec_requires_subreddits_and_has_no_credentials() -> None:
    spec = RedditSource.spec()
    assert spec.connector_type == "reddit"
    assert spec.config_schema["required"] == ["subreddits"]
    assert spec.credentials_schema["properties"]["publishing_token"]["x-lodge-secret"]
    assert not spec.credentials_schema.get("required")


def test_spec_lists_sort_enum() -> None:
    schema = RedditSource.spec().config_schema["properties"]["sort"]
    assert set(schema["enum"]) == {"hot", "new", "top", "rising", "controversial"}


def test_preview_output_kinds_is_tables() -> None:
    assert RedditSource.preview_output_kinds({}) == ("tables",)


# -----------------------------------------------------------------------------
# Subreddit-name validation
# -----------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["programming", "rust", "AskHistorians", "C_S_T"])
def test_valid_subreddit_accepted(name: str) -> None:
    assert _is_valid_subreddit(name) is True


@pytest.mark.parametrize(
    "name",
    ["", "ab", "x" * 22, "1abc", "a-b", "a b", "a.b", "AskMeAnything!"],
)
def test_invalid_subreddit_rejected(name: str) -> None:
    assert _is_valid_subreddit(name) is False


def test_strips_r_prefix() -> None:
    source = RedditSource(
        credentials={},
        config={"subreddits": ["r/programming", "/r/rust", "AskHistorians"]},
    )
    assert source._subreddits == ["programming", "rust", "AskHistorians"]


def test_rejects_too_many_subreddits() -> None:
    with pytest.raises(RedditConfigError, match="max"):
        RedditSource(
            credentials={},
            config={"subreddits": [f"sub{i:02d}" for i in range(25)]},
        )


# -----------------------------------------------------------------------------
# Config validation
# -----------------------------------------------------------------------------


def test_rejects_invalid_sort() -> None:
    with pytest.raises(RedditConfigError, match="sort"):
        RedditSource(credentials={}, config=_config(sort="best"))


def test_rejects_invalid_top_window() -> None:
    with pytest.raises(RedditConfigError, match="top_window"):
        RedditSource(credentials={}, config=_config(sort="top", top_window="century"))


def test_rejects_non_boolean_include_nsfw() -> None:
    with pytest.raises(RedditConfigError, match="include_nsfw"):
        RedditSource(credentials={}, config=_config(include_nsfw="false"))


@pytest.mark.parametrize("bad", [0, 1001, True, "50"])
def test_rejects_out_of_range_max_posts(bad: Any) -> None:
    with pytest.raises(RedditConfigError, match="max_posts_per_subreddit_per_sync"):
        RedditSource(credentials={}, config=_config(max_posts_per_subreddit_per_sync=bad))


def test_repr_does_not_leak_credentials() -> None:
    source = RedditSource(credentials={"secret": "never-render"}, config=_config())
    assert "never-render" not in repr(source)


# -----------------------------------------------------------------------------
# Helpers
# -----------------------------------------------------------------------------


def test_unix_to_iso_converts_seconds() -> None:
    assert _unix_to_iso(1716000000) == "2024-05-18T02:40:00+00:00"


def test_unix_to_iso_handles_floats() -> None:
    assert _unix_to_iso(1716000000.5) == "2024-05-18T02:40:00+00:00"


def test_unix_to_iso_returns_none_for_bad_input() -> None:
    assert _unix_to_iso(None) is None
    assert _unix_to_iso("1716000000") is None
    assert _unix_to_iso(0) is None


def test_row_from_post_builds_full_row() -> None:
    row = _row_from_post(
        subreddit="programming",
        sort="hot",
        rank=1,
        post=_post(post_id="xyz", title="Test", score=500),
        synced_at="2026-05-19T12:00:00+00:00",
    )
    assert row is not None
    assert row["subreddit"] == "programming"
    assert row["post_id"] == "xyz"
    assert row["rank"] == 1
    assert row["sort"] == "hot"
    assert row["score"] == 500
    assert row["created_iso"] == "2024-05-18T02:40:00+00:00"
    assert row["permalink"].startswith("https://www.reddit.com/r/programming/")
    assert row["over_18"] is False
    assert row["synced_at"] == "2026-05-19T12:00:00+00:00"


def test_row_from_post_returns_none_without_post_id() -> None:
    post = _post()
    del post["id"]
    row = _row_from_post(
        subreddit="programming",
        sort="hot",
        rank=1,
        post=post,
        synced_at="2026-05-19T12:00:00+00:00",
    )
    assert row is None


# -----------------------------------------------------------------------------
# check_connection
# -----------------------------------------------------------------------------


def test_check_connection_succeeds_with_listing_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(_listing([])).encode())

    _patch_clients(monkeypatch, handler)
    source = RedditSource(credentials={}, config=_config())
    ok, reason = source.check_connection()
    assert ok is True


def test_check_connection_reports_404_as_missing_subreddit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(404, content=b"{}")

    _patch_clients(monkeypatch, handler)
    source = RedditSource(credentials={}, config={"subreddits": ["nonexistentsub"]})
    ok, reason = source.check_connection()
    assert ok is False
    assert reason is not None and "does not exist" in reason


def test_check_connection_reports_403_as_private(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(403, content=b"{}")

    _patch_clients(monkeypatch, handler)
    source = RedditSource(credentials={}, config={"subreddits": ["privatesub"]})
    ok, reason = source.check_connection()
    assert ok is False
    assert reason is not None and ("private" in reason or "quarantined" in reason)


def test_check_connection_reports_429(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(429, content=b"")

    _patch_clients(monkeypatch, handler)
    source = RedditSource(credentials={}, config=_config())
    ok, reason = source.check_connection()
    assert ok is False
    assert reason is not None and "rate-limited" in reason


# -----------------------------------------------------------------------------
# Stream iteration
# -----------------------------------------------------------------------------


def test_stream_yields_one_record_per_post(monkeypatch: pytest.MonkeyPatch) -> None:
    body = _listing([_post(post_id="p1", title="One"), _post(post_id="p2", title="Two")])

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(body).encode())

    _patch_clients(monkeypatch, handler)
    source = RedditSource(credentials={}, config=_config())
    records = _async_collect(
        source.streams()[0].read_records(SyncMode.INCREMENTAL, stream_state=None)
    )
    assert [r.data["post_id"] for r in records] == ["p1", "p2"]
    assert [r.data["rank"] for r in records] == [1, 2]


def test_stream_skips_nsfw_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    body = _listing(
        [
            _post(post_id="sfw", title="OK", over_18=False),
            _post(post_id="nsfw", title="Adult", over_18=True),
        ]
    )

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(body).encode())

    _patch_clients(monkeypatch, handler)
    source = RedditSource(credentials={}, config=_config())
    records = _async_collect(
        source.streams()[0].read_records(SyncMode.INCREMENTAL, stream_state=None)
    )
    assert [r.data["post_id"] for r in records] == ["sfw"]


def test_stream_includes_nsfw_when_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    body = _listing([_post(post_id="sfw", over_18=False), _post(post_id="nsfw", over_18=True)])

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(body).encode())

    _patch_clients(monkeypatch, handler)
    source = RedditSource(credentials={}, config=_config(include_nsfw=True))
    records = _async_collect(
        source.streams()[0].read_records(SyncMode.INCREMENTAL, stream_state=None)
    )
    assert {r.data["post_id"] for r in records} == {"sfw", "nsfw"}


def test_stream_respects_max_posts(monkeypatch: pytest.MonkeyPatch) -> None:
    body = _listing([_post(post_id=f"p{i}") for i in range(10)])

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(body).encode())

    _patch_clients(monkeypatch, handler)
    source = RedditSource(credentials={}, config=_config(max_posts_per_subreddit_per_sync=3))
    records = _async_collect(
        source.streams()[0].read_records(SyncMode.INCREMENTAL, stream_state=None)
    )
    assert len(records) == 3


def test_stream_paginates_via_after_cursor(monkeypatch: pytest.MonkeyPatch) -> None:
    page1 = _listing([_post(post_id=f"p1-{i}") for i in range(2)], after="t3_lastp1")
    page2 = _listing([_post(post_id=f"p2-{i}") for i in range(2)], after=None)

    def handler(request: httpx.Request) -> httpx.Response:
        after = request.url.params.get("after")
        if after == "t3_lastp1":
            return httpx.Response(200, content=json.dumps(page2).encode())
        return httpx.Response(200, content=json.dumps(page1).encode())

    _patch_clients(monkeypatch, handler)
    source = RedditSource(credentials={}, config=_config(max_posts_per_subreddit_per_sync=4))
    records = _async_collect(
        source.streams()[0].read_records(SyncMode.INCREMENTAL, stream_state=None)
    )
    assert {r.data["post_id"] for r in records} == {"p1-0", "p1-1", "p2-0", "p2-1"}


@pytest.mark.parametrize("status_code", [403, 404])
def test_stream_surfaces_private_or_missing_subreddit_as_skipped_record(
    monkeypatch: pytest.MonkeyPatch, status_code: int
) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code, content=b"")

    _patch_clients(monkeypatch, handler)
    source = RedditSource(credentials={}, config=_config(subreddits=["programming", "python"]))
    records = _async_collect(
        source.streams()[0].read_records(SyncMode.INCREMENTAL, stream_state=None)
    )
    assert len(records) == 1
    assert records[0].data["status"] == "skipped"
    assert records[0].data["subreddit"] == "programming"
    assert [item.item for item in source.skipped_items] == ["programming"]
    assert f"HTTP {status_code}" in records[0].data["skip_reason"]
    assert records[0].data["error"] is None


def test_stream_surfaces_retryable_fetch_failure_as_error_record(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(500, content=b"")

    _patch_clients(monkeypatch, handler)
    source = RedditSource(credentials={}, config=_config())
    records = _async_collect(
        source.streams()[0].read_records(SyncMode.INCREMENTAL, stream_state=None)
    )
    assert len(records) == 1
    assert records[0].data["status"] == "error"
    assert records[0].data["subreddit"] == "programming"
    assert "HTTP 500" in records[0].data["error"]


def test_stream_passes_top_window_for_top_sort(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When sort=top, the t= query parameter must be set so Reddit
    returns the requested window (the operator's choice of hour /
    day / week / etc.)."""

    captured: dict[str, str | None] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["t"] = request.url.params.get("t")
        return httpx.Response(200, content=json.dumps(_listing([])).encode())

    _patch_clients(monkeypatch, handler)
    source = RedditSource(credentials={}, config=_config(sort="top", top_window="week"))
    _async_collect(source.streams()[0].read_records(SyncMode.INCREMENTAL, stream_state=None))
    assert captured["t"] == "week"


# -----------------------------------------------------------------------------
# Error classification
# -----------------------------------------------------------------------------


def _http_status_error(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", f"{reddit_module._REDDIT_BASE}/r/x/hot.json")
    response = httpx.Response(status, request=request)
    return httpx.HTTPStatusError("boom", request=request, response=response)


def test_categorize_error_maps_config_error_to_config_invalid() -> None:
    assert RedditSource.categorize_error(RedditConfigError("x")).kind == "config_invalid"


def test_categorize_error_maps_403_to_permission_drift() -> None:
    error = RedditSource.categorize_error(_http_status_error(403))
    assert error.kind == "permission_drift"


def test_categorize_error_maps_404_to_config_invalid() -> None:
    error = RedditSource.categorize_error(_http_status_error(404))
    assert error.kind == "config_invalid"


def test_categorize_error_maps_429_with_retry_after() -> None:
    request = httpx.Request("GET", f"{reddit_module._REDDIT_BASE}/r/x/hot.json")
    response = httpx.Response(429, headers={"Retry-After": "60"}, request=request)
    exc = httpx.HTTPStatusError("too many", request=request, response=response)
    error = RedditSource.categorize_error(exc)
    assert error.kind == "rate_limited"
    assert error.retry_after == 60


def test_categorize_error_maps_5xx_to_upstream_5xx() -> None:
    assert RedditSource.categorize_error(_http_status_error(503)).kind == "upstream_5xx"


def test_categorize_error_maps_network() -> None:
    assert RedditSource.categorize_error(httpx.ConnectError("dns")).kind == "network"


def test_stream_class_declares_internal_state_and_no_documents() -> None:
    assert RedditSubredditStream.state_mode == "internal"
    assert RedditSubredditStream.emit_documents is False
    assert RedditSubredditStream.cursor_field is None
