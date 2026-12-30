"""Adaptive Web Pages connector behavior."""

from __future__ import annotations

import uuid
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from backend.core.agent.workflow_automation.connector_types import canonical_connector_type
from backend.core.connectors.sources import SourceRegistry
from backend.core.connectors.sources.firecrawl.durable_scrape import (
    ScrapeCheckpoint,
    fingerprint_items,
)
from backend.core.connectors.sources.web_pages import WebPagesSource
from backend.core.connectors.sources.web_pages.fetch import (
    NativeFetchError,
    fetch_native,
    native_row,
)
from backend.tests.support.decompression_bomb import (
    PEAK_BUDGET_BYTES,
    async_traced_peak,
    bomb_response,
)

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _allow_public_test_urls(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "backend.core.connectors.sources.web_pages.config.public_fetch_target_allowed",
        lambda _canonical: (True, "ok"),
    )


class _Runtime:
    def __init__(self, urls: list[str]) -> None:
        self.checkpoint = ScrapeCheckpoint(
            job_id=uuid.uuid4(),
            items_fingerprint=fingerprint_items(urls),
            total_items=len(urls),
        )
        self.commits: list[list[dict[str, Any]]] = []
        self.persisted: list[ScrapeCheckpoint] = []

    def prepare(self, items, stream_state):
        del items, stream_state
        return self.checkpoint

    def commit_rows(self, rows, *, final_batch):
        del final_batch
        self.commits.append(list(rows))
        return {"id": "table-id", "mode": "upsert"}

    def candidate_checkpoint(self, **kwargs):
        return replace(
            self.checkpoint,
            next_item_index=kwargs["next_item_index"],
            emitted_rows=kwargs["emitted_rows"],
            successful_rows=kwargs["successful_rows"],
            error_rows=kwargs["error_rows"],
            table_id="table-id",
            batches=self.checkpoint.batches + 1,
        )

    def persist(self, checkpoint):
        self.persisted.append(checkpoint)
        self.checkpoint = checkpoint


def _source(**config: Any) -> WebPagesSource:
    return WebPagesSource(
        credentials={"firecrawl_api_key": "test-key"},
        config={
            "seed_mode": "list",
            "seed_urls": ["https://example.com/page"],
            "firecrawl_api_base_url": "https://firecrawl.example",
            **config,
        },
    )


def test_web_pages_is_registered_with_automatic_default() -> None:
    assert SourceRegistry.get("web_pages") is WebPagesSource
    source = _source()
    assert source._strategy == "automatic"
    assert source.predict_table_names({}) == ["web_pages"]
    assert source.spec().display_name == "Web Pages"
    assert canonical_connector_type("web fetch") == "web_pages"


def test_direct_url_validation_is_bounded_and_cached_per_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def allow(canonical):
        calls.append(canonical.host)
        return True, "ok"

    monkeypatch.setattr(
        "backend.core.connectors.sources.web_pages.config.public_fetch_target_allowed",
        allow,
    )
    source = WebPagesSource(
        credentials={},
        config={
            "seed_mode": "list",
            "seed_urls": [
                "https://example.com/one",
                "https://example.com/two",
            ],
        },
    )
    assert len(source._configured_urls) == 2
    assert calls == ["example.com"]
    with pytest.raises(ValueError, match="at least one URL"):
        WebPagesSource(credentials={}, config={"seed_mode": "list", "seed_urls": []})


def test_web_pages_checkpoint_uses_an_isolated_state_key() -> None:
    job_id = uuid.uuid4()
    checkpoint = ScrapeCheckpoint(
        job_id=job_id,
        items_fingerprint="fingerprint",
        total_items=1,
    )
    state = checkpoint.as_state(checkpoint_key="web_pages_fetch")
    assert "firecrawl_scrape" not in state
    assert (
        ScrapeCheckpoint.from_state(
            state,
            job_id=job_id,
            items_fingerprint="fingerprint",
            total_items=1,
            checkpoint_key="web_pages_fetch",
        )
        == checkpoint
    )


def test_datatable_seed_preserves_metadata_and_known_retrieval_method(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = uuid.uuid4()
    table_id = uuid.uuid4()
    source = WebPagesSource(
        credentials={},
        config={
            "seed_mode": "datatable",
            "seed_datatable_id": str(table_id),
            "seed_column": "profile_url",
        },
    )
    table = SimpleNamespace(id=table_id, project_id=project_id)

    class FakeSession:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def get(self, _model, _id):
            return table

    monkeypatch.setattr(
        "backend.core.tables.storage.tiered_read.read_rows",
        lambda *_args, **_kwargs: SimpleNamespace(
            columns=["school", "profile_url", "season", "retrieval_method"],
            rows=[
                {
                    "school": "Wisconsin",
                    "profile_url": "https://example.com/athlete",
                    "season": "2025-26",
                    "retrieval_method": "firecrawl",
                }
            ],
        ),
    )
    source.bind_runtime(
        session_factory=lambda: FakeSession(),
        connector=SimpleNamespace(project_id=project_id),
    )
    item = source._resolve_items()[0]
    assert item.url == "https://example.com/athlete"
    assert item.preferred_method == "firecrawl"
    assert '"school": "Wisconsin"' in (item.input_metadata or "")


def test_datatable_seed_refuses_cross_project_read() -> None:
    table_id = uuid.uuid4()
    source = WebPagesSource(
        credentials={},
        config={
            "seed_mode": "datatable",
            "seed_datatable_id": str(table_id),
            "seed_column": "url",
        },
    )
    table = SimpleNamespace(id=table_id, project_id=uuid.uuid4())

    class FakeSession:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def get(self, _model, _id):
            return table

    source.bind_runtime(
        session_factory=lambda: FakeSession(),
        connector=SimpleNamespace(project_id=uuid.uuid4()),
    )
    with pytest.raises(ValueError, match="different project"):
        source._resolve_items()


@pytest.mark.asyncio
async def test_native_fetch_streams_and_bounds_response_body() -> None:
    body = (
        b"<html><head><title>Roster</title></head><body>"
        + b"athlete " * 40
        + b'<a href="/athletes/one">Profile</a></body></html>'
    )
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                request=request,
                headers={"content-type": "text/html", "etag": '"v1"'},
                content=body,
            )
        )
    )
    try:
        page = await fetch_native(
            SimpleNamespace(_max_page_bytes=10_000), client, "https://example.com/page"
        )
    finally:
        await client.aclose()
    row = native_row(page, input_metadata='{"school":"Wisconsin"}')
    assert row["retrieval_method"] == "http"
    assert row["title"] == "Roster"
    assert row["etag"] == '"v1"'
    assert row["input_metadata"] == '{"school":"Wisconsin"}'
    assert row["content_hash"]
    assert row["links"] == "https://example.com/athletes/one"


@pytest.mark.asyncio
async def test_native_fetch_rejects_oversized_page_before_buffering_all_content() -> None:
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                request=request,
                headers={"content-type": "text/html", "content-length": "5000"},
                content=b"x",
            )
        )
    )
    try:
        with pytest.raises(NativeFetchError, match="Content-Length"):
            await fetch_native(
                SimpleNamespace(_max_page_bytes=1000), client, "https://example.com/page"
            )
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_native_fetch_revalidates_every_redirect_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    checked_hosts: list[str] = []

    def allow_only_public(canonical):
        checked_hosts.append(canonical.host)
        if canonical.host == "private.example":
            return False, "resolved to a private address"
        return True, "ok"

    monkeypatch.setattr(
        "backend.core.connectors.sources.web_pages.config.public_fetch_target_allowed",
        allow_only_public,
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            302,
            request=request,
            headers={"location": "https://private.example/internal"},
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        with pytest.raises(ValueError, match="not a public fetch target"):
            await fetch_native(
                SimpleNamespace(_max_page_bytes=1000), client, "https://example.com/page"
            )
    finally:
        await client.aclose()
    assert checked_hosts == ["example.com", "private.example"]


@pytest.mark.asyncio
async def test_automatic_mode_falls_back_to_firecrawl_for_javascript_shell(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _source()
    runtime = _Runtime(["https://example.com/page"])
    source._durable = runtime  # type: ignore[assignment]
    real_client = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "example.com":
            return httpx.Response(
                200,
                request=request,
                headers={"content-type": "text/html"},
                text='<div id="root"></div><script></script><script></script><script></script>',
            )
        return httpx.Response(
            200,
            request=request,
            json={
                "success": True,
                "data": {
                    "markdown": "# Rendered roster\n" + "athlete " * 40,
                    "html": "<h1>Rendered roster</h1>",
                    "metadata": {"statusCode": 200, "title": "Rendered roster"},
                },
            },
        )

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", factory)
    rows = [
        record.data
        async for record in source.streams()[0].read_records(sync_mode=None, stream_state=None)
    ]
    assert len(rows) == 1
    assert rows[0]["status"] == "ok"
    assert rows[0]["retrieval_method"] == "firecrawl"
    assert rows[0]["fallback_reason"] == "javascript_shell"
    assert runtime.persisted[-1].next_item_index == 1


@pytest.mark.asyncio
async def test_http_only_surfaces_url_level_error_without_firecrawl(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _source(retrieval_strategy="http_only")
    runtime = _Runtime(["https://example.com/page"])
    source._durable = runtime  # type: ignore[assignment]
    real_client = httpx.AsyncClient
    calls: list[str] = []

    def factory(*args, **kwargs):
        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request.url.host or "")
            return httpx.Response(403, request=request)

        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", factory)
    rows = [
        record.data
        async for record in source.streams()[0].read_records(sync_mode=None, stream_state=None)
    ]
    assert rows[0]["status"] == "error"
    assert rows[0]["error"] == "native HTTP returned 403"
    assert set(calls) == {"example.com"}


@pytest.mark.asyncio
async def test_automatic_mode_does_not_send_rejected_redirect_to_firecrawl(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _source()
    source._durable = _Runtime(["https://example.com/page"])  # type: ignore[assignment]
    real_client = httpx.AsyncClient
    calls: list[str] = []

    def safety(canonical):
        return (False, "private target") if canonical.host == "private.example" else (True, "ok")

    def factory(*args, **kwargs):
        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request.url.host or "")
            return httpx.Response(
                302,
                request=request,
                headers={"location": "https://private.example/internal"},
            )

        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(
        "backend.core.connectors.sources.web_pages.config.public_fetch_target_allowed", safety
    )
    monkeypatch.setattr(httpx, "AsyncClient", factory)
    rows = [
        record.data
        async for record in source.streams()[0].read_records(sync_mode=None, stream_state=None)
    ]
    assert rows[0]["status"] == "error"
    assert "private target" in rows[0]["error"]
    assert calls == ["example.com"]


class TestJavaScriptShellDetection:
    """A 200 OK that contains the app but not the page must not be stored as a
    successful fetch.

    The rule used to be an absolute floor -- text >= 200 characters meant
    "real". A client-rendered roster page returns ~600 KB of framework with a
    few hundred characters of nav text, so it cleared the floor and was recorded
    as ``ok``. The old rule flagged none of the
    content-free pages in a sample. Nothing downstream could distinguish "this school has no
    roster" from "we never waited for the roster to render".

    Calibration from that sample: unrendered shells sit at a text/markup ratio
    of p90 = 0.0035, server-rendered pages at p10 = 0.0101.
    """

    @staticmethod
    def _shell_body(text: str, *, markup_bytes: int) -> bytes:
        filler = b"<script>var x=1;</script>" * (markup_bytes // 25)
        return b"<html><body>" + text.encode() + filler + b"</body></html>"

    def test_the_case_that_exposed_this(self) -> None:
        """248 characters of nav text inside 600 KB of framework. Cleared the
        old 200-character floor and was stored as a healthy page."""
        from backend.core.connectors.sources.web_pages.fetch import (
            _looks_like_javascript_shell,
        )

        text = "Rowing Roster Players Coaching Staff " * 7  # ~259 chars
        body = self._shell_body(text, markup_bytes=600_000)
        assert _looks_like_javascript_shell(body, text) is True

    def test_shell_with_substantial_nav_text_is_still_a_shell(self) -> None:
        """The 1,200-3,000 character band: 457 pages, every one content-free.
        An absolute threshold cannot catch these at all."""
        from backend.core.connectors.sources.web_pages.fetch import (
            _looks_like_javascript_shell,
        )

        text = "Navigation " * 200  # ~2,200 chars
        body = self._shell_body(text, markup_bytes=600_000)
        assert _looks_like_javascript_shell(body, text) is True

    def test_server_rendered_page_is_never_flagged(self) -> None:
        """The constraint that matters for cost: healthy pages must not be sent
        to a renderer. 0 false positives across 890 real pages."""
        from backend.core.connectors.sources.web_pages.fetch import (
            _looks_like_javascript_shell,
        )

        text = "Real roster content. " * 500  # ~10,500 chars
        body = self._shell_body(text, markup_bytes=700_000)
        assert _looks_like_javascript_shell(body, text) is False

    def test_short_page_with_small_markup_is_not_a_shell(self) -> None:
        """A genuinely brief page has small HTML too. Without this guard every
        stub and error body would be re-fetched through a renderer for nothing."""
        from backend.core.connectors.sources.web_pages.fetch import (
            _looks_like_javascript_shell,
        )

        text = "Page not found"
        body = b"<html><body>Page not found</body></html>"
        assert _looks_like_javascript_shell(body, text) is False

    def test_tiny_spa_shell_is_caught_regardless_of_size(self) -> None:
        """A hand-written SPA index can be a few dozen bytes. The size guard
        that protects short real pages must not gate this path -- an earlier
        draft ordered these checks the other way round and stopped detecting
        exactly the shells the connector already handled."""
        from backend.core.connectors.sources.web_pages.fetch import (
            _looks_like_javascript_shell,
        )

        body = b'<div id="root"></div><script></script><script></script><script></script>'
        assert len(body) < 100
        assert _looks_like_javascript_shell(body, "") is True

    def test_ratio_decides_rather_than_length(self) -> None:
        """Identical text, different markup weight: only the heavy one is a
        shell. Pins that the axis is the ratio, not the character count."""
        from backend.core.connectors.sources.web_pages.fetch import (
            _looks_like_javascript_shell,
        )

        text = "Some modest content on a page. " * 20  # ~620 chars
        light = b"<html><body>" + text.encode() + b"</body></html>"
        heavy = self._shell_body(text, markup_bytes=600_000)
        assert _looks_like_javascript_shell(light, text) is False
        assert _looks_like_javascript_shell(heavy, text) is True


@pytest.mark.asyncio
async def test_identical_bodies_for_distinct_urls_are_flagged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A site that ignores part of the URL serves one page N times.

    This is the failure that motivated the check: 15 season URLs, 15 rows with
    status ok and the requested URL echoed back, one body between them. Nothing
    downstream could tell that apart from 15 real pages, and 32% of a 1,511-page
    corpus was silently duplicated this way. The hash was always computed; it
    was never compared.
    """
    urls = [
        "https://example.com/roster/2013-2014",
        "https://example.com/roster/2014-2015",
        "https://example.com/roster/2015-2016",
    ]
    source = _source(seed_urls=urls)
    runtime = _Runtime(urls)
    source._durable = runtime  # type: ignore[assignment]

    body = "<html><body>" + ("Same roster every time. " * 400) + "</body></html>"

    def handler(request: httpx.Request) -> httpx.Response:
        # The site ignores the season segment and returns its default page.
        return httpx.Response(
            200, request=request, headers={"content-type": "text/html"}, text=body
        )

    real_client = httpx.AsyncClient

    def fake_client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", fake_client)

    rows = [
        record.data
        async for record in source.streams()[0].read_records(sync_mode=None, stream_state=None)
    ]

    assert len(rows) == 3
    assert all(row["status"] == "ok" for row in rows)
    # First occurrence is the original; the rest point back at it.
    assert rows[0]["duplicate_of_url"] is None
    assert rows[1]["duplicate_of_url"] == "https://example.com/roster/2013-2014"
    assert rows[2]["duplicate_of_url"] == "https://example.com/roster/2013-2014"


@pytest.mark.asyncio
async def test_distinct_bodies_are_not_flagged(monkeypatch: pytest.MonkeyPatch) -> None:
    """The guard against crying wolf: genuinely different pages must stay clean,
    or the signal is worthless on a healthy crawl."""
    urls = ["https://example.com/roster/2013-14", "https://example.com/roster/2014-15"]
    source = _source(seed_urls=urls)
    runtime = _Runtime(urls)
    source._durable = runtime  # type: ignore[assignment]

    def handler(request: httpx.Request) -> httpx.Response:
        season = str(request.url).rsplit("/", 1)[-1]
        text = f"<html><body>Roster for {season}. " + ("Rower name. " * 400) + "</body></html>"
        return httpx.Response(
            200, request=request, headers={"content-type": "text/html"}, text=text
        )

    real_client = httpx.AsyncClient

    def fake_client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", fake_client)

    rows = [
        record.data
        async for record in source.streams()[0].read_records(sync_mode=None, stream_state=None)
    ]

    assert len(rows) == 2
    assert all(row["duplicate_of_url"] is None for row in rows)


@pytest.mark.asyncio
async def test_repeating_the_same_url_is_not_a_duplicate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only a COLLISION ACROSS URLS is evidence of an ignored parameter. The
    same URL fetched twice legitimately returns the same bytes."""
    urls = ["https://example.com/roster", "https://example.com/roster"]
    source = _source(seed_urls=urls)
    runtime = _Runtime(urls)
    source._durable = runtime  # type: ignore[assignment]

    body = "<html><body>" + ("Roster. " * 400) + "</body></html>"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, request=request, headers={"content-type": "text/html"}, text=body
        )

    real_client = httpx.AsyncClient

    def fake_client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", fake_client)

    rows = [
        record.data
        async for record in source.streams()[0].read_records(sync_mode=None, stream_state=None)
    ]
    assert all(row["duplicate_of_url"] is None for row in rows)


@pytest.mark.asyncio
async def test_native_fetch_refuses_a_gzip_bomb_without_decoding_it() -> None:
    accept_encodings: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        accept_encodings.append(request.headers.get("accept-encoding"))
        return bomb_response(request, asynchronous=True, headers={"content-type": "text/html"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    cap = 1024 * 1024
    try:
        outcome, peak = await async_traced_peak(
            lambda: fetch_native(
                SimpleNamespace(_max_page_bytes=cap), client, "https://example.com/page"
            )
        )
    finally:
        await client.aclose()

    assert isinstance(outcome, NativeFetchError)
    assert f"page exceeds max_page_bytes ({cap})" in str(outcome)
    assert peak < PEAK_BUDGET_BYTES
    assert accept_encodings == ["gzip, deflate"]


@pytest.mark.asyncio
async def test_heavy_pages_are_saved_in_smaller_batches(monkeypatch: pytest.MonkeyPatch) -> None:
    urls = [f"https://example.com/{n}" for n in range(6)]
    source = _source(seed_urls=urls, max_concurrency=2)
    runtime = _Runtime(urls)
    source._durable = runtime  # type: ignore[assignment]
    stream = source.streams()[0]

    async def fetch(_native, _firecrawl, item):
        return {"requested_url": item.url, "url": item.url, "status": "ok", "html": "x" * 100}

    monkeypatch.setattr(stream, "_fetch_one", fetch)
    monkeypatch.setattr("backend.core.connectors.sources.web_pages.stream.BATCH_CHARS", 300)
    rows = [r.data async for r in stream.read_records(sync_mode=None, stream_state=None)]

    assert len(rows) == 6
    assert [len(batch) for batch in runtime.commits] == [4, 2]


@pytest.mark.parametrize("content_type", ["application/json;charset=UTF-8", "text/csv"])
def test_a_data_file_is_read_as_it_is(content_type: str) -> None:
    from backend.core.connectors.sources.web_pages.fetch import NativePage, native_row

    body = b'{"teams": [{"name": "Badgers"}]}'
    row = native_row(
        NativePage(
            requested_url="https://example.com/teams",
            final_url="https://example.com/teams",
            status_code=200,
            content_type=content_type,
            body=body,
            etag=None,
            last_modified=None,
            duration_ms=1,
        ),
        input_metadata=None,
    )
    assert row["status"] == "ok" and row["markdown"] == body.decode()
