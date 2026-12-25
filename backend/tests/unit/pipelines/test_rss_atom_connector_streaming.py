"""Tests for the rss_atom connector source."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.unit.pipelines.rss_atom_connector_helpers import *  # noqa: F403


def test_stream_yields_one_record_per_entry(monkeypatch: pytest.MonkeyPatch) -> None:
    feed_url = "https://example.com/feed.xml"
    feed_body = _atom_feed(
        _atom_entry(entry_id="urn:e:1", title="One", link="https://example.com/1")
        + "\n"
        + _atom_entry(entry_id="urn:e:2", title="Two", link="https://example.com/2")
    )
    _patch_async_client(monkeypatch, {feed_url: feed_body})

    source = RSSAtomSource(credentials={}, config=_config(feed_urls=[feed_url]))
    stream = source.streams()[0]
    records = _async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))

    ids = [r.data["entry_id"] for r in records]
    assert ids == ["urn:e:1", "urn:e:2"]
    assert all(r.data["feed_url"] == feed_url for r in records)
    assert all(r.data["feed_title"] == "Lodge Test Feed" for r in records)


def test_stream_emits_composite_key_across_feeds(monkeypatch: pytest.MonkeyPatch) -> None:
    feed_a = "https://a.example.com/feed"
    feed_b = "https://b.example.com/feed"
    body_a = _atom_feed(_atom_entry(entry_id="shared-id", title="A1"), title="Feed A")
    body_b = _atom_feed(_atom_entry(entry_id="shared-id", title="B1"), title="Feed B")
    _patch_async_client(monkeypatch, {feed_a: body_a, feed_b: body_b})

    source = RSSAtomSource(credentials={}, config=_config(feed_urls=[feed_a, feed_b]))
    stream = source.streams()[0]
    records = _async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))

    keys = [(r.data["feed_url"], r.data["entry_id"]) for r in records]
    assert (feed_a, "shared-id") in keys
    assert (feed_b, "shared-id") in keys
    assert len(set(keys)) == len(keys), "composite key must dedupe"


def test_stream_skips_entries_at_or_before_prior_cursor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    feed_url = "https://example.com/feed.xml"
    feed_body = _atom_feed(
        _atom_entry(entry_id="urn:e:old", published="2026-05-18T10:00:00Z")
        + "\n"
        + _atom_entry(entry_id="urn:e:edge", published="2026-05-19T00:00:00Z")
        + "\n"
        + _atom_entry(entry_id="urn:e:new", published="2026-05-19T12:00:00Z")
    )
    _patch_async_client(monkeypatch, {feed_url: feed_body})

    prior_cursor = "2026-05-19T00:00:00+00:00"  # excludes "urn:e:edge" and "urn:e:old"
    source = RSSAtomSource(credentials={}, config=_config(feed_urls=[feed_url]))
    stream = source.streams()[0]
    state = {"feeds": {feed_url: {"published_at": prior_cursor}}}
    records = _async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=state))

    ids = [r.data["entry_id"] for r in records]
    assert ids == ["urn:e:new"]


def test_stream_respects_max_entries_per_feed_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    feed_url = "https://example.com/feed.xml"
    entries = "\n".join(
        _atom_entry(
            entry_id=f"urn:e:{i}",
            title=f"E{i}",
            link=f"https://example.com/{i}",
            published=f"2026-05-{(i % 28) + 1:02d}T10:00:00Z",
        )
        for i in range(10)
    )
    _patch_async_client(monkeypatch, {feed_url: _atom_feed(entries)})

    source = RSSAtomSource(
        credentials={},
        config=_config(
            feed_urls=[feed_url],
            initial_lookback_days=3650,
            max_entries_per_feed_per_sync=3,
        ),
    )
    stream = source.streams()[0]
    records = _async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))

    assert len(records) == 3


def test_first_sync_skips_entries_outside_initial_lookback_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    feed_url = "https://example.com/feed.xml"
    feed_body = _atom_feed(
        _atom_entry(
            entry_id="urn:e:ancient",
            title="Ancient",
            published="2000-01-01T00:00:00Z",
        )
        + "\n"
        + _atom_entry(
            entry_id="urn:e:recent",
            title="Recent",
            published="2099-12-31T23:59:59Z",
        )
    )
    _patch_async_client(monkeypatch, {feed_url: feed_body})

    source = RSSAtomSource(
        credentials={},
        config=_config(feed_urls=[feed_url], initial_lookback_days=30),
    )
    stream = source.streams()[0]
    records = _async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))

    ids = [r.data["entry_id"] for r in records]
    assert ids == ["urn:e:recent"]


def test_stream_swallows_per_feed_fetch_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    good_url = "https://good.example.com/feed"
    bad_url = "https://bad.example.com/feed"

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == good_url:
            return httpx.Response(200, content=_atom_feed(_atom_entry()))
        return httpx.Response(503, content=b"upstream is down")

    _patch_async_client(monkeypatch, {good_url: handler, bad_url: handler})

    source = RSSAtomSource(credentials={}, config=_config(feed_urls=[good_url, bad_url]))
    stream = source.streams()[0]
    records = _async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))

    feed_urls = {r.data["feed_url"] for r in records}
    assert feed_urls == {good_url}


def test_stream_swallows_per_feed_network_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    good_url = "https://good.example.com/feed"
    bad_url = "https://broken.example.com/feed"

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == good_url:
            return httpx.Response(200, content=_atom_feed(_atom_entry()))
        raise httpx.ConnectError("dns failed")

    _patch_async_client(monkeypatch, {good_url: handler, bad_url: handler})

    source = RSSAtomSource(credentials={}, config=_config(feed_urls=[good_url, bad_url]))
    stream = source.streams()[0]
    records = _async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))

    assert len(records) == 1


def test_stream_parses_rss_two_feeds(monkeypatch: pytest.MonkeyPatch) -> None:
    feed_url = "https://example.com/rss"
    feed_body = _rss_feed(_rss_item())
    _patch_async_client(monkeypatch, {feed_url: feed_body})

    source = RSSAtomSource(credentials={}, config=_config(feed_urls=[feed_url]))
    stream = source.streams()[0]
    records = _async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))

    assert len(records) == 1
    assert records[0].data["entry_id"] == "https://example.com/post-1"
    assert records[0].data["title"] == "RSS Hello"


def test_get_updated_state_returns_pending_feeds_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    feed_url = "https://example.com/feed.xml"
    feed_body = _atom_feed(_atom_entry(entry_id="urn:e:1", published="2026-05-19T10:00:00Z"))
    _patch_async_client(monkeypatch, {feed_url: feed_body})

    source = RSSAtomSource(credentials={}, config=_config(feed_urls=[feed_url]))
    stream = source.streams()[0]
    records = _async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))

    final = stream.get_updated_state(None, records[-1].data)
    assert feed_url in final["feeds"]
    assert final["feeds"][feed_url]["published_at"] == "2026-05-19T10:00:00+00:00"


def test_first_sync_marks_feed_seen_even_with_no_new_entries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    feed_url = "https://example.com/feed.xml"
    feed_body = _atom_feed(_atom_entry(entry_id="urn:e:ancient", published="2000-01-01T00:00:00Z"))
    _patch_async_client(monkeypatch, {feed_url: feed_body})

    source = RSSAtomSource(
        credentials={},
        config=_config(feed_urls=[feed_url], initial_lookback_days=30),
    )
    stream = source.streams()[0]
    _async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))

    pending = source._pending_feeds_state
    assert feed_url in pending
    assert "published_at" in pending[feed_url]


def test_datatable_seed_mode_requires_bind_runtime(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When seed_mode=datatable and ``bind_runtime`` was never called,
    resolving feed URLs raises a clear RSSAtomConfigError instead of
    silently returning zero feeds.
    """

    source = RSSAtomSource(
        credentials={},
        config={
            "seed_mode": "datatable",
            "seed_datatable_id": str(uuid.uuid4()),
            "seed_url_column": "url",
        },
    )

    with pytest.raises(RSSAtomConfigError, match="bind_runtime"):
        source._resolve_feed_urls()


# -----------------------------------------------------------------------------
# Error classification
# -----------------------------------------------------------------------------
