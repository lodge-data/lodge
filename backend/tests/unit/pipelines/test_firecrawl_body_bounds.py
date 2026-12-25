"""Firecrawl responses are decoded within a cap, never in full first.

Firecrawl runs at a customer-configured ``api_base_url``, so every client that
talks to it is a client of a host Lodge does not control. Each test serves a
real gzip bomb (64 KiB on the wire, 64 MiB decoded) through respx, which
patches the inner httpcore transport, so the bounded transport the code builds
stays in the path. The sync client cap is lowered so the 64 MiB bomb overflows
it; the cap itself is exercised, not replaced.
"""

from __future__ import annotations

import gzip
import json
import uuid
from dataclasses import replace
from typing import Any

import httpx
import pytest
import respx

import backend.core.connectors.sources.firecrawl.request_operations as request_operations
from backend.core.connectors.sources.firecrawl import FirecrawlSource
from backend.core.connectors.sources.firecrawl.durable_scrape import (
    ScrapeCheckpoint,
    fingerprint_items,
)
from backend.core.connectors.sources.web_pages import WebPagesSource
from backend.core.io.http_body import BodyTooLargeError
from backend.tests.support.decompression_bomb import (
    PEAK_BUDGET_BYTES,
    async_traced_peak,
    bomb_response,
    traced_peak,
)
from backend.tests.unit.pipelines.firecrawl_connector_helpers import (
    _crawl_config,
    _creds,
    _extract_config,
    _map_config,
    _scrape_config,
    _search_config,
)

pytestmark = pytest.mark.unit

_CAP = 1024 * 1024
_BASE = "https://firecrawl.customer.example"


@pytest.fixture(autouse=True)
def _small_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(request_operations, "FIRECRAWL_MAX_RESPONSE_BYTES", _CAP, raising=False)


def _bomb(request: httpx.Request) -> httpx.Response:
    return bomb_response(request, asynchronous=True, headers={"content-type": "application/json"})


def _source(config: dict[str, Any]) -> FirecrawlSource:
    return FirecrawlSource(credentials=_creds(), config={**config, "api_base_url": _BASE})


async def _read_all(source: Any) -> list[dict[str, Any]]:
    stream = source.streams()[0]
    return [r.data async for r in stream.read_records(sync_mode=None, stream_state=None)]


def _assert_too_large(outcome: Any) -> None:
    assert isinstance(outcome, BodyTooLargeError), outcome
    assert f"{_CAP}-byte limit" in str(outcome)


@pytest.mark.asyncio
async def test_scrape_bomb_is_an_error_row_not_a_full_decode(
    mock_httpx: respx.MockRouter,
) -> None:
    accept_encodings: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        accept_encodings.append(request.headers.get("accept-encoding"))
        if json.loads(request.content)["url"] == "https://example.com/bomb":
            return _bomb(request)
        return httpx.Response(
            200, json={"success": True, "data": {"markdown": "# ok", "metadata": {}}}
        )

    mock_httpx.post(f"{_BASE}/v1/scrape").mock(side_effect=handler)
    # One good page beside the bomb: a sync where every item fails is a config
    # error, so the bomb's own row is only visible next to a successful one.
    source = _source(
        _scrape_config(seed_items=["https://example.com/good", "https://example.com/bomb"])
    )

    outcome, peak = await async_traced_peak(lambda: _read_all(source))

    assert not isinstance(outcome, BaseException), outcome
    rows = {row["url"]: row for row in outcome}
    assert rows["https://example.com/good"]["status"] == "ok"
    assert rows["https://example.com/bomb"]["status"] == "error"
    assert f"{_CAP}-byte limit" in rows["https://example.com/bomb"]["error"]
    assert peak < PEAK_BUDGET_BYTES
    assert accept_encodings == ["gzip, deflate", "gzip, deflate"]


@pytest.mark.asyncio
async def test_search_bomb_raises_the_http_error_the_sync_reports(
    mock_httpx: respx.MockRouter,
) -> None:
    mock_httpx.post(f"{_BASE}/v1/search").mock(side_effect=_bomb)
    source = _source(_search_config(seed_items=["claude"]))

    outcome, peak = await async_traced_peak(lambda: _read_all(source))

    _assert_too_large(outcome)
    assert peak < PEAK_BUDGET_BYTES


@pytest.mark.asyncio
async def test_map_bomb_raises_the_http_error_the_sync_reports(
    mock_httpx: respx.MockRouter,
) -> None:
    mock_httpx.post(f"{_BASE}/v1/map").mock(side_effect=_bomb)
    source = _source(_map_config())

    outcome, peak = await async_traced_peak(lambda: _read_all(source))

    _assert_too_large(outcome)
    assert peak < PEAK_BUDGET_BYTES


@pytest.mark.asyncio
async def test_error_status_bomb_is_bounded_before_the_error_excerpt(
    mock_httpx: respx.MockRouter,
) -> None:
    mock_httpx.post(f"{_BASE}/v1/map").mock(
        side_effect=lambda request: bomb_response(request, asynchronous=True, status_code=500)
    )
    source = _source(_map_config())

    outcome, peak = await async_traced_peak(lambda: _read_all(source))

    _assert_too_large(outcome)
    assert peak < PEAK_BUDGET_BYTES


@pytest.mark.asyncio
async def test_crawl_submit_bomb_raises_the_http_error_the_sync_reports(
    mock_httpx: respx.MockRouter,
) -> None:
    mock_httpx.post(f"{_BASE}/v1/crawl").mock(side_effect=_bomb)
    source = _source(_crawl_config())

    outcome, peak = await async_traced_peak(lambda: _read_all(source))

    _assert_too_large(outcome)
    assert peak < PEAK_BUDGET_BYTES


@pytest.mark.asyncio
async def test_crawl_status_bomb_is_a_partial_row(mock_httpx: respx.MockRouter) -> None:
    mock_httpx.post(f"{_BASE}/v1/crawl").mock(
        return_value=httpx.Response(200, json={"success": True, "id": "crawl-1"})
    )
    mock_httpx.get(f"{_BASE}/v1/crawl/crawl-1").mock(side_effect=_bomb)
    source = _source(_crawl_config())

    outcome, peak = await async_traced_peak(lambda: _read_all(source))

    assert not isinstance(outcome, BaseException), outcome
    assert [row["status"] for row in outcome] == ["partial"]
    assert f"{_CAP}-byte limit" in outcome[0]["error"]
    assert peak < PEAK_BUDGET_BYTES


@pytest.mark.asyncio
async def test_crawl_pagination_bomb_keeps_earlier_pages_and_reports_partial(
    mock_httpx: respx.MockRouter,
) -> None:
    mock_httpx.post(f"{_BASE}/v1/crawl").mock(
        return_value=httpx.Response(200, json={"success": True, "id": "crawl-1"})
    )
    # respx tries routes in order and a route without params matches any
    # query, so the second page's route has to be registered first.
    mock_httpx.get(f"{_BASE}/v1/crawl/crawl-1", params={"skip": "1"}).mock(side_effect=_bomb)
    mock_httpx.get(f"{_BASE}/v1/crawl/crawl-1").mock(
        return_value=httpx.Response(
            200,
            json={
                "status": "completed",
                "completed": 2,
                "data": [
                    {
                        "markdown": "# first",
                        "metadata": {"sourceURL": "https://example.com/1", "statusCode": 200},
                    }
                ],
                "next": f"{_BASE}/v1/crawl/crawl-1?skip=1",
            },
        )
    )
    source = _source(_crawl_config())

    outcome, peak = await async_traced_peak(lambda: _read_all(source))

    assert not isinstance(outcome, BaseException), outcome
    assert [row["status"] for row in outcome] == ["ok", "partial"]
    assert f"{_CAP}-byte limit" in outcome[1]["error"]
    assert peak < PEAK_BUDGET_BYTES


@pytest.mark.asyncio
async def test_extract_bomb_raises_the_http_error_the_sync_reports(
    mock_httpx: respx.MockRouter,
) -> None:
    mock_httpx.post(f"{_BASE}/v2/scrape").mock(side_effect=_bomb)
    source = _source(_extract_config())

    outcome, peak = await async_traced_peak(lambda: _read_all(source))

    _assert_too_large(outcome)
    assert peak < PEAK_BUDGET_BYTES


def test_firecrawl_check_connection_refuses_a_bomb(mock_httpx: respx.MockRouter) -> None:
    mock_httpx.get(f"{_BASE}/").mock(
        side_effect=lambda request: bomb_response(request, asynchronous=False)
    )
    source = _source(_scrape_config())

    outcome, peak = traced_peak(source.check_connection)

    assert not isinstance(outcome, BaseException), outcome
    ok, reason = outcome
    assert ok is False
    assert reason is not None and "byte limit" in reason
    assert peak < PEAK_BUDGET_BYTES


@pytest.fixture
def public_seed_urls(monkeypatch: pytest.MonkeyPatch) -> None:
    """Treat every seed URL as public, so building the source does no DNS lookup."""
    monkeypatch.setattr(
        "backend.core.connectors.sources.web_pages.config.public_fetch_target_allowed",
        lambda _canonical: (True, "ok"),
    )


def _web_pages_source(**config: Any) -> WebPagesSource:
    return WebPagesSource(
        credentials={"firecrawl_api_key": "test-key"},
        config={
            "seed_mode": "list",
            "seed_urls": ["https://example.com/page"],
            "firecrawl_api_base_url": _BASE,
            "retrieval_strategy": "firecrawl_only",
            **config,
        },
    )


@pytest.mark.usefixtures("public_seed_urls")
def test_web_pages_check_connection_refuses_a_bomb(mock_httpx: respx.MockRouter) -> None:
    mock_httpx.get(f"{_BASE}/").mock(
        side_effect=lambda request: bomb_response(request, asynchronous=False)
    )
    source = _web_pages_source()

    outcome, peak = traced_peak(source.check_connection)

    assert not isinstance(outcome, BaseException), outcome
    ok, reason = outcome
    assert ok is False
    assert reason is not None and "byte limit" in reason
    assert peak < PEAK_BUDGET_BYTES


class _Runtime:
    """The durable-table seam of the Web Pages stream, kept in memory."""

    def __init__(self, urls: list[str]) -> None:
        self.checkpoint = ScrapeCheckpoint(
            job_id=uuid.uuid4(),
            items_fingerprint=fingerprint_items(urls),
            total_items=len(urls),
        )

    def prepare(self, items: Any, stream_state: Any) -> ScrapeCheckpoint:
        del items, stream_state
        return self.checkpoint

    def commit_rows(self, rows: Any, *, final_batch: bool) -> dict[str, Any]:
        del rows, final_batch
        return {"name": "web_pages", "table_id": "table-id"}

    def candidate_checkpoint(self, **kwargs: Any) -> ScrapeCheckpoint:
        return replace(
            self.checkpoint,
            next_item_index=kwargs["next_item_index"],
            emitted_rows=kwargs["emitted_rows"],
            successful_rows=kwargs["successful_rows"],
            error_rows=kwargs["error_rows"],
            table_id="table-id",
            batches=self.checkpoint.batches + 1,
        )

    def persist(self, checkpoint: ScrapeCheckpoint) -> None:
        self.checkpoint = checkpoint

    def summary(self) -> dict[str, Any]:
        return {}


@pytest.mark.asyncio
@pytest.mark.usefixtures("public_seed_urls")
async def test_web_pages_firecrawl_fetch_bomb_is_an_error_row(
    mock_httpx: respx.MockRouter,
) -> None:
    mock_httpx.post(f"{_BASE}/v1/scrape").mock(side_effect=_bomb)
    source = _web_pages_source()
    source._durable = _Runtime(["https://example.com/page"])  # type: ignore[assignment]

    outcome, peak = await async_traced_peak(lambda: _read_all(source))

    assert not isinstance(outcome, BaseException), outcome
    assert [row["status"] for row in outcome] == ["error"]
    assert f"{_CAP}-byte limit" in outcome[0]["error"]
    assert peak < PEAK_BUDGET_BYTES


@pytest.mark.asyncio
async def test_bounded_client_still_parses_a_normal_scrape_response(
    mock_httpx: respx.MockRouter,
) -> None:
    """A compressed, ordinary-sized response decodes through the bounded client."""
    body = json.dumps({"success": True, "data": {"markdown": "# ok", "metadata": {}}}).encode()
    mock_httpx.post(f"{_BASE}/v1/scrape").mock(
        return_value=httpx.Response(
            200, headers={"content-encoding": "gzip"}, content=gzip.compress(body)
        )
    )
    source = _source(_scrape_config(seed_items=["https://example.com/a"]))

    rows = await _read_all(source)

    assert [row["status"] for row in rows] == ["ok"]
    assert rows[0]["markdown"] == "# ok"
