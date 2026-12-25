"""Tests for the GDELT DOC API connector source."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest

from backend.core.connectors.sources import gdelt as gdelt_module
from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.gdelt import (
    GDELTConfigError,
    GDELTQueryStream,
    GDELTSource,
    _gdelt_seendate_to_iso,
    _row_from_article,
)
from backend.core.connectors.sources.registry import SourceRegistry

pytestmark = pytest.mark.unit


def _article(
    *,
    url: str = "https://example.com/article-1",
    title: str = "Example article",
    seendate: str = "20260519T120000Z",
    domain: str = "example.com",
    language: str = "English",
    source_country: str = "United States",
) -> dict[str, Any]:
    return {
        "url": url,
        "url_mobile": "",
        "title": title,
        "seendate": seendate,
        "socialimage": "https://example.com/img.jpg",
        "domain": domain,
        "language": language,
        "sourcecountry": source_country,
    }


def _config(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {"queries": ["climate change"]}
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


def test_gdelt_is_registered() -> None:
    assert SourceRegistry.get("gdelt") is GDELTSource


def test_spec_requires_queries_and_has_no_credentials() -> None:
    spec = GDELTSource.spec()
    assert spec.connector_type == "gdelt"
    assert spec.config_schema["required"] == ["queries"]
    assert spec.credentials_schema.get("properties") == {}


def test_preview_output_kinds_is_tables() -> None:
    assert GDELTSource.preview_output_kinds({}) == ("tables",)


# -----------------------------------------------------------------------------
# Config validation
# -----------------------------------------------------------------------------


@pytest.mark.parametrize("bad", [None, [], "climate change", [42]])
def test_rejects_malformed_queries(bad: Any) -> None:
    with pytest.raises(GDELTConfigError):
        GDELTSource(credentials={}, config={"queries": bad})


def test_rejects_too_many_queries() -> None:
    with pytest.raises(GDELTConfigError, match="max"):
        GDELTSource(credentials={}, config={"queries": [f"q{i}" for i in range(15)]})


def test_rejects_oversized_query() -> None:
    huge = "a" * 3000
    with pytest.raises(GDELTConfigError, match="exceeds"):
        GDELTSource(credentials={}, config={"queries": [huge]})


def test_dedupes_queries_preserving_order() -> None:
    source = GDELTSource(
        credentials={},
        config={"queries": ["climate", "  climate  ", "AI", "climate"]},
    )
    assert source._queries == ["climate", "AI"]


def test_rejects_invalid_timespan() -> None:
    with pytest.raises(GDELTConfigError, match="timespan"):
        GDELTSource(credentials={}, config=_config(timespan="2years"))


def test_default_timespan_is_1d() -> None:
    source = GDELTSource(credentials={}, config=_config())
    assert source._timespan == "1d"


@pytest.mark.parametrize("bad", [0, 251, True, "100"])
def test_rejects_out_of_range_max_articles(bad: Any) -> None:
    with pytest.raises(GDELTConfigError, match="max_articles_per_query_per_sync"):
        GDELTSource(credentials={}, config=_config(max_articles_per_query_per_sync=bad))


def test_repr_does_not_leak_credentials() -> None:
    source = GDELTSource(credentials={"secret": "never-render"}, config=_config())
    assert "never-render" not in repr(source)


# -----------------------------------------------------------------------------
# Helpers
# -----------------------------------------------------------------------------


def test_seendate_to_iso_converts_compact_form() -> None:
    assert _gdelt_seendate_to_iso("20260519T120000Z") == "2026-05-19T12:00:00+00:00"


@pytest.mark.parametrize(
    "bad",
    ["", "2026-05-19", "20260519120000Z", "20260519T1200Z", None, 1716000000],
)
def test_seendate_to_iso_returns_none_for_bad_input(bad: Any) -> None:
    assert _gdelt_seendate_to_iso(bad) is None


def test_row_from_article_populates_columns() -> None:
    row = _row_from_article(
        query="climate change",
        article=_article(
            url="https://nyt.com/x",
            title="A story",
            seendate="20260519T100000Z",
            language="English",
            source_country="United States",
        ),
        synced_at="2026-05-19T12:00:00+00:00",
    )
    assert row is not None
    assert row["query"] == "climate change"
    assert row["url"] == "https://nyt.com/x"
    assert row["title"] == "A story"
    assert row["seendate"] == "20260519T100000Z"
    assert row["seendate_iso"] == "2026-05-19T10:00:00+00:00"
    assert row["language"] == "English"
    assert row["source_country"] == "United States"
    assert row["synced_at"] == "2026-05-19T12:00:00+00:00"


def test_row_from_article_returns_none_without_url() -> None:
    article = _article()
    del article["url"]
    row = _row_from_article(
        query="x",
        article=article,
        synced_at="2026-05-19T12:00:00+00:00",
    )
    assert row is None


# -----------------------------------------------------------------------------
# check_connection
# -----------------------------------------------------------------------------


def test_check_connection_succeeds_with_articles_field(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps({"articles": []}).encode())

    _patch_clients(monkeypatch, handler)
    source = GDELTSource(credentials={}, config=_config())
    ok, reason = source.check_connection()
    assert ok is True


def test_check_connection_reports_400_as_query_problem(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(400, content=b"bad")

    _patch_clients(monkeypatch, handler)
    source = GDELTSource(credentials={}, config=_config())
    ok, reason = source.check_connection()
    assert ok is False
    assert reason is not None and "query" in reason.lower()


def test_check_connection_reports_429(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(429, content=b"")

    _patch_clients(monkeypatch, handler)
    source = GDELTSource(credentials={}, config=_config())
    ok, reason = source.check_connection()
    assert ok is False
    assert reason is not None and "rate-limited" in reason


# -----------------------------------------------------------------------------
# Stream iteration
# -----------------------------------------------------------------------------


def test_stream_yields_one_record_per_article(monkeypatch: pytest.MonkeyPatch) -> None:
    body = {
        "articles": [
            _article(url="https://a.test/1", seendate="20260519T120000Z"),
            _article(url="https://a.test/2", seendate="20260519T110000Z"),
        ]
    }

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(body).encode())

    _patch_clients(monkeypatch, handler)
    source = GDELTSource(credentials={}, config=_config())
    records = _async_collect(
        source.streams()[0].read_records(SyncMode.INCREMENTAL, stream_state=None)
    )
    assert [r.data["url"] for r in records] == ["https://a.test/1", "https://a.test/2"]


def test_stream_stops_at_prior_cursor(monkeypatch: pytest.MonkeyPatch) -> None:
    body = {
        "articles": [
            _article(url="https://a/new", seendate="20260519T120000Z"),
            _article(url="https://a/seen", seendate="20260519T100000Z"),
            _article(url="https://a/old", seendate="20260519T080000Z"),
        ]
    }

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(body).encode())

    _patch_clients(monkeypatch, handler)
    source = GDELTSource(credentials={}, config=_config())
    stream = source.streams()[0]
    state = {"latest_seendate": "2026-05-19T10:00:00+00:00"}
    records = _async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=state))
    assert [r.data["url"] for r in records] == ["https://a/new"]


def test_stream_passes_timespan_and_query_to_api(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, str | None] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["query"] = request.url.params.get("query")
        captured["timespan"] = request.url.params.get("timespan")
        captured["mode"] = request.url.params.get("mode")
        captured["maxrecords"] = request.url.params.get("maxrecords")
        return httpx.Response(200, content=json.dumps({"articles": []}).encode())

    _patch_clients(monkeypatch, handler)
    source = GDELTSource(
        credentials={},
        config=_config(queries=["earthquake"], timespan="1w", max_articles_per_query_per_sync=50),
    )
    _async_collect(source.streams()[0].read_records(SyncMode.INCREMENTAL, stream_state=None))
    assert captured["query"] == "earthquake"
    assert captured["timespan"] == "1w"
    assert captured["mode"] == "ArtList"
    assert captured["maxrecords"] == "50"


def test_stream_returns_silently_on_400(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(400, content=b"")

    _patch_clients(monkeypatch, handler)
    source = GDELTSource(credentials={}, config=_config())
    records = _async_collect(
        source.streams()[0].read_records(SyncMode.INCREMENTAL, stream_state=None)
    )
    assert records == []


def test_get_updated_state_advances_per_query_cursor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    body = {
        "articles": [
            _article(url="https://a/1", seendate="20260519T120000Z"),
        ]
    }

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(body).encode())

    _patch_clients(monkeypatch, handler)
    source = GDELTSource(credentials={}, config=_config())
    stream = source.streams()[0]
    records = _async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))
    new_state = stream.get_updated_state(None, records[-1].data)
    assert new_state == {"latest_seendate": "2026-05-19T12:00:00+00:00"}


def test_two_streams_populate_shared_accumulator(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        q = request.url.params.get("query", "")
        body = {"articles": [_article(url=f"https://a.test/{q.replace(' ', '_')}/1")]}
        return httpx.Response(200, content=json.dumps(body).encode())

    _patch_clients(monkeypatch, handler)
    source = GDELTSource(credentials={}, config=_config(queries=["climate", "ai safety"]))
    for stream in source.streams():
        _async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))
    assert len(source._accumulator) == 2
    assert {row["query"] for row in source._accumulator} == {"climate", "ai safety"}


# -----------------------------------------------------------------------------
# Error classification
# -----------------------------------------------------------------------------


def _http_status_error(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", gdelt_module._GDELT_DOC_API)
    response = httpx.Response(status, request=request)
    return httpx.HTTPStatusError("boom", request=request, response=response)


def test_categorize_error_maps_config_to_config_invalid() -> None:
    assert GDELTSource.categorize_error(GDELTConfigError("x")).kind == "config_invalid"


def test_categorize_error_maps_400_to_config_invalid() -> None:
    assert GDELTSource.categorize_error(_http_status_error(400)).kind == "config_invalid"


def test_categorize_error_maps_429_with_retry_after() -> None:
    request = httpx.Request("GET", gdelt_module._GDELT_DOC_API)
    response = httpx.Response(429, headers={"Retry-After": "30"}, request=request)
    exc = httpx.HTTPStatusError("boom", request=request, response=response)
    error = GDELTSource.categorize_error(exc)
    assert error.kind == "rate_limited"
    assert error.retry_after == 30


def test_categorize_error_maps_5xx_to_upstream_5xx() -> None:
    assert GDELTSource.categorize_error(_http_status_error(503)).kind == "upstream_5xx"


def test_categorize_error_maps_network() -> None:
    assert GDELTSource.categorize_error(httpx.ConnectError("dns")).kind == "network"


def test_stream_class_metadata() -> None:
    assert GDELTQueryStream.state_mode == "internal"
    assert GDELTQueryStream.emit_documents is False
    assert GDELTQueryStream.cursor_field == "seendate_iso"


# -----------------------------------------------------------------------------
# Pacing and refused runs
# -----------------------------------------------------------------------------


def _ok_body() -> dict[str, Any]:
    return {"articles": [_article()]}


def test_queries_are_spaced_so_the_provider_does_not_refuse_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GDELT allows one request every five seconds; a source with several
    queries must space them rather than fire them back to back."""
    _patch_clients(monkeypatch, lambda request: httpx.Response(200, content=json.dumps(_ok_body())))
    slept: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        slept.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    source = GDELTSource(credentials={}, config=_config(queries=["one", "two", "three"]))
    for stream in source.streams():
        _async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))

    # The first request leaves at once; each later one waits out the gap.
    assert len(slept) == 2, slept
    assert all(0 < wait <= gdelt_module._REQUEST_GAP_SECONDS for wait in slept), slept


def test_a_run_refused_on_every_query_fails_instead_of_reporting_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A throttled run knows nothing about the world. Reporting success is
    what let the connector read as healthy while its layer went stale."""
    _patch_clients(monkeypatch, lambda request: httpx.Response(429, text="slow down"))

    async def fake_sleep(seconds: float) -> None:
        return None

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    source = GDELTSource(credentials={}, config=_config(queries=["one", "two"]))
    for stream in source.streams():
        assert _async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None)) == []

    with pytest.raises(gdelt_module.GDELTFetchError) as caught:
        source.finalize_sync(
            session_factory=lambda: None,
            connector=object(),
            processed_document_ids=[],
        )
    assert caught.value.throttled is True
    assert "2 queries" in str(caught.value)
    error = GDELTSource.categorize_error(caught.value)
    assert error.kind == "rate_limited"


def test_a_run_that_answered_with_no_new_articles_is_a_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Nothing new is not the same as nothing fetched."""
    _patch_clients(
        monkeypatch, lambda request: httpx.Response(200, content=json.dumps({"articles": []}))
    )

    async def fake_sleep(seconds: float) -> None:
        return None

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    committed: dict[str, Any] = {}

    def fake_commit(**kwargs: Any) -> dict[str, Any]:
        committed.update(kwargs)
        return {"rows": 0, "mode": "upsert", "id": "t"}

    monkeypatch.setattr(
        "backend.core.connectors.sources.gdelt.source.commit_tabular_table", fake_commit
    )
    source = GDELTSource(credentials={}, config=_config(queries=["one"]))
    for stream in source.streams():
        _async_collect(stream.read_records(SyncMode.INCREMENTAL, stream_state=None))

    summary = source.finalize_sync(
        session_factory=lambda: None,
        connector=_FakeConnector(),
        processed_document_ids=[],
    )
    assert summary == {"gdelt": {"tables": [{"rows": 0, "mode": "upsert", "id": "t"}]}}
    assert committed["rows"] == []


class _FakeConnector:
    id = "connector-1"
