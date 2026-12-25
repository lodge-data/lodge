"""Tests for the rss_atom connector source."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.unit.pipelines.rss_atom_connector_helpers import *  # noqa: F403


def _patch_sync_client(monkeypatch: pytest.MonkeyPatch, handler) -> None:
    """Route every ``httpx.Client`` instance through ``handler``.

    The trick: we capture the *real* ``Client.__init__`` before
    overriding it, then in the override we hand the real init a
    MockTransport built from ``handler``. Without capturing the real
    init first, the override would call the patched version and
    recurse until the stack blows out.
    """

    transport = httpx.MockTransport(handler)
    real_init = httpx.Client.__init__

    def _patched_init(self: httpx.Client, *args: Any, **kwargs: Any) -> None:
        kwargs["transport"] = transport
        real_init(self, *args, **kwargs)

    monkeypatch.setattr(httpx.Client, "__init__", _patched_init)


def test_check_connection_returns_true_for_datatable_mode_without_io(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = RSSAtomSource(
        credentials={},
        config={
            "seed_mode": "datatable",
            "seed_datatable_id": str(uuid.uuid4()),
            "seed_url_column": "url",
        },
    )

    def _no_network(request: httpx.Request) -> httpx.Response:
        raise AssertionError("check_connection must not hit the network in datatable mode")

    _patch_sync_client(monkeypatch, _no_network)
    ok, reason = source.check_connection()
    assert ok is True
    assert reason is None


def test_check_connection_succeeds_for_valid_feed(monkeypatch: pytest.MonkeyPatch) -> None:
    feed_body = _atom_feed(_atom_entry())
    source = RSSAtomSource(credentials={}, config=_config())

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=feed_body,
            headers={"content-type": "application/atom+xml"},
        )

    _patch_sync_client(monkeypatch, handler)
    ok, reason = source.check_connection()
    assert ok is True
    assert reason is None


def test_check_connection_fails_when_response_is_not_a_feed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = RSSAtomSource(credentials={}, config=_config())

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<html><body>not a feed</body></html>")

    _patch_sync_client(monkeypatch, handler)
    ok, reason = source.check_connection()
    assert ok is False
    assert reason is not None and "did not parse" in reason


@pytest.mark.parametrize(
    ("status", "match"),
    [
        (401, "authentication"),
        (403, "authentication"),
        (429, "rate-limited"),
        (500, "HTTP 500"),
    ],
)
def test_check_connection_reports_http_failures(
    monkeypatch: pytest.MonkeyPatch,
    status: int,
    match: str,
) -> None:
    source = RSSAtomSource(credentials={}, config=_config())

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, content=b"")

    _patch_sync_client(monkeypatch, handler)
    ok, reason = source.check_connection()
    assert ok is False
    assert reason is not None and match in reason


def test_check_connection_handles_network_error(monkeypatch: pytest.MonkeyPatch) -> None:
    source = RSSAtomSource(credentials={}, config=_config())

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("dns lookup failed")

    _patch_sync_client(monkeypatch, handler)
    ok, reason = source.check_connection()
    assert ok is False
    assert reason is not None


# -----------------------------------------------------------------------------
# Helper unit tests
# -----------------------------------------------------------------------------


def test_struct_time_to_iso_returns_utc_iso_string() -> None:
    st = time.gmtime(1748275200)  # 2025-05-26T16:00:00Z
    assert _struct_time_to_iso(st) == "2025-05-26T16:00:00+00:00"


def test_struct_time_to_iso_returns_none_for_non_struct_time() -> None:
    assert _struct_time_to_iso(None) is None
    assert _struct_time_to_iso("2025-05-26") is None


def test_build_entry_id_prefers_entry_id_over_link() -> None:
    class _E:
        id = "urn:lodge:1"

    assert _build_entry_id(_E(), link="https://example.com/post", title="Hi") == "urn:lodge:1"


def test_build_entry_id_falls_back_to_link_when_id_missing() -> None:
    class _E:
        pass

    assert (
        _build_entry_id(_E(), link="https://example.com/post-2", title="Hi")
        == "https://example.com/post-2"
    )


def test_build_entry_id_falls_back_to_hash_when_no_id_or_link() -> None:
    class _E:
        published = "2026-05-19"

    derived = _build_entry_id(_E(), link=None, title="Some Title")
    assert derived.startswith("sha1:")
    assert len(derived) > 8


def test_extract_tags_joins_terms_with_comma() -> None:
    class _E:
        tags = [{"term": "rust"}, {"term": "python"}, {"term": ""}, {"term": "  go  "}]

    assert _extract_tags(_E()) == "rust, python, go"


def test_extract_tags_returns_none_for_no_tags() -> None:
    class _E:
        tags = []

    assert _extract_tags(_E()) is None


def test_extract_enclosure_pulls_first_enclosure_url_and_type() -> None:
    class _E:
        enclosures = [
            {"href": "https://example.com/a.mp3", "type": "audio/mpeg"},
            {"href": "https://example.com/b.mp3", "type": "audio/mpeg"},
        ]

    assert _extract_enclosure(_E()) == ("https://example.com/a.mp3", "audio/mpeg")


def test_extract_enclosure_falls_back_to_links_with_rel_enclosure() -> None:
    class _E:
        enclosures = []
        links = [
            {"rel": "alternate", "href": "https://example.com/post"},
            {"rel": "enclosure", "href": "https://example.com/audio.mp3", "type": "audio/mpeg"},
        ]

    assert _extract_enclosure(_E()) == ("https://example.com/audio.mp3", "audio/mpeg")


def test_row_from_entry_populates_expected_columns() -> None:
    class _E:
        id = "urn:lodge:1"
        title = "Hello"
        link = "https://example.com/post"
        published = "2025-05-26T16:00:00Z"
        published_parsed = time.gmtime(1748275200)
        updated = "2025-05-26T16:05:00Z"
        updated_parsed = time.gmtime(1748275500)
        author = "Author Name"
        summary = "Short summary"
        content = [{"value": "<p>Body</p>", "type": "text/html"}]
        tags = [{"term": "news"}]
        enclosures = []
        links = []

    row = _row_from_entry(
        feed_url="https://example.com/feed.xml",
        feed_title="Lodge Test Feed",
        entry=_E(),
        fetched_at="2026-05-19T12:00:00+00:00",
    )

    assert row["feed_url"] == "https://example.com/feed.xml"
    assert row["feed_title"] == "Lodge Test Feed"
    assert row["entry_id"] == "urn:lodge:1"
    assert row["title"] == "Hello"
    assert row["link"] == "https://example.com/post"
    assert row["published_at"] == "2025-05-26T16:00:00+00:00"
    assert row["updated_at"] == "2025-05-26T16:05:00+00:00"
    assert row["author"] == "Author Name"
    assert row["summary"] == "Short summary"
    assert row["content"] == "<p>Body</p>"
    assert row["content_type"] == "text/html"
    assert row["tags"] == "news"
    assert row["fetched_at"] == "2026-05-19T12:00:00+00:00"


# -----------------------------------------------------------------------------
# Stream iteration
# -----------------------------------------------------------------------------
