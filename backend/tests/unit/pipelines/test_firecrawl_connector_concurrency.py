"""Concurrency contracts for DataTable-scale Firecrawl scraping."""

# ruff: noqa: F403,F405,I001

from __future__ import annotations

from backend.tests.unit.pipelines.firecrawl_connector_helpers import *  # noqa: F403


def _disable_retry_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.core.connectors.sources.firecrawl import request_operations
    from backend.core.connectors.sources.http_retry import (
        async_httpx_request_with_retries as real_request_with_retries,
    )

    async def request_without_wait(client: Any, method: str, url: str, **kwargs: Any) -> Any:
        return await real_request_with_retries(
            client,
            method,
            url,
            sleep=lambda _delay: asyncio.sleep(0),
            **kwargs,
        )

    monkeypatch.setattr(
        request_operations,
        "async_httpx_request_with_retries",
        request_without_wait,
    )


@pytest.mark.asyncio
async def test_scrape_uses_bounded_concurrency_and_preserves_seed_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    urls = [f"https://example.com/{index}" for index in range(12)]
    active = 0
    max_active = 0
    lock = asyncio.Lock()

    async def handler(req: httpx.Request) -> httpx.Response:
        nonlocal active, max_active
        body = json.loads(req.content.decode())
        async with lock:
            active += 1
            max_active = max(max_active, active)
        await asyncio.sleep(0.01)
        async with lock:
            active -= 1
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {
                    "markdown": body["url"],
                    "metadata": {"statusCode": 200},
                },
            },
        )

    source = FirecrawlSource(
        credentials=_creds(),
        config=_scrape_config(seed_items=urls, max_concurrency=4),
    )
    _patch_async_client(monkeypatch, handler)

    rows = [
        record.data
        async for record in source.streams()[0].read_records(sync_mode=None, stream_state=None)
    ]

    assert max_active == 4
    assert [row["url"] for row in rows] == urls


@pytest.mark.asyncio
async def test_datatable_seed_drives_one_concurrent_scrape_stream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = uuid.uuid4()
    datatable_id = uuid.uuid4()
    urls = [f"https://example.com/table/{index}" for index in range(9)]
    active = 0
    max_active = 0

    class FakeSession:
        def __enter__(self) -> FakeSession:
            return self

        def __exit__(self, *_: Any) -> None:
            return None

        def get(self, _model: Any, _id: Any) -> Any:
            return SimpleNamespace(id=datatable_id, project_id=project_id)

    monkeypatch.setattr(
        "backend.core.tables.storage.tiered_read.read_rows",
        lambda *_args, **_kwargs: SimpleNamespace(
            columns=["profile_url"],
            rows=[{"profile_url": url} for url in urls],
        ),
    )

    async def handler(req: httpx.Request) -> httpx.Response:
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.01)
        active -= 1
        body = json.loads(req.content.decode())
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {
                    "markdown": body["url"],
                    "metadata": {"statusCode": 200},
                },
            },
        )

    source = FirecrawlSource(
        credentials=_creds(),
        config={
            "operation": "scrape",
            "seed_mode": "datatable",
            "seed_datatable_id": str(datatable_id),
            "seed_column": "profile_url",
            "max_concurrency": 3,
        },
    )
    source.bind_runtime(
        session_factory=lambda: FakeSession(),
        connector=SimpleNamespace(project_id=project_id),
    )
    _patch_async_client(monkeypatch, handler)

    rows = [
        record.data
        async for record in source.streams()[0].read_records(sync_mode=None, stream_state=None)
    ]

    assert max_active == 3
    assert [row["url"] for row in rows] == urls


@pytest.mark.asyncio
async def test_non_scrape_operations_remain_serial(monkeypatch: pytest.MonkeyPatch) -> None:
    active = 0
    max_active = 0

    async def handler(req: httpx.Request) -> httpx.Response:
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.01)
        active -= 1
        body = json.loads(req.content.decode())
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": [{"url": f"https://example.com/{body['query']}"}],
            },
        )

    source = FirecrawlSource(
        credentials=_creds(),
        config=_search_config(max_concurrency=8),
    )
    _patch_async_client(monkeypatch, handler)

    rows = [
        record.data
        async for record in source.streams()[0].read_records(sync_mode=None, stream_state=None)
    ]

    assert len(rows) == 2
    assert max_active == 1


@pytest.mark.asyncio
async def test_concurrent_scrape_retries_one_item_without_replaying_siblings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sibling_finished = False
    calls: dict[str, int] = {}

    async def handler(req: httpx.Request) -> httpx.Response:
        nonlocal sibling_finished
        body = json.loads(req.content.decode())
        url = body["url"]
        calls[url] = calls.get(url, 0) + 1
        if url.endswith("/failure") and calls[url] < 3:
            raise httpx.ConnectError("connection refused", request=req)
        await asyncio.sleep(0.02)
        sibling_finished = True
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {"markdown": "ok", "metadata": {"statusCode": 200}},
            },
        )

    source = FirecrawlSource(
        credentials=_creds(),
        config=_scrape_config(
            seed_items=[
                "https://example.com/failure",
                "https://example.com/sibling",
            ],
            max_concurrency=2,
        ),
    )
    _patch_async_client(monkeypatch, handler)
    _disable_retry_wait(monkeypatch)

    rows = [
        record.data
        async for record in source.streams()[0].read_records(sync_mode=None, stream_state=None)
    ]

    assert sibling_finished is True
    assert [row["url"] for row in rows] == [
        "https://example.com/failure",
        "https://example.com/sibling",
    ]
    assert calls == {
        "https://example.com/failure": 3,
        "https://example.com/sibling": 1,
    }


@pytest.mark.asyncio
async def test_concurrent_scrape_isolates_one_exhausted_transport_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: dict[str, int] = {}

    async def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode())
        url = body["url"]
        calls[url] = calls.get(url, 0) + 1
        if url.endswith("/failure"):
            raise httpx.ConnectError("connection refused", request=req)
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {"markdown": "ok", "metadata": {"statusCode": 200}},
            },
        )

    source = FirecrawlSource(
        credentials=_creds(),
        config=_scrape_config(
            seed_items=[
                "https://example.com/failure",
                "https://example.com/sibling",
            ],
            max_concurrency=2,
        ),
    )
    _patch_async_client(monkeypatch, handler)
    _disable_retry_wait(monkeypatch)

    rows = [
        record.data
        async for record in source.streams()[0].read_records(sync_mode=None, stream_state=None)
    ]

    assert rows[0]["status"] == "error"
    assert "after bounded retries" in rows[0]["error"]
    assert rows[1]["status"] == "ok"
    assert calls == {
        "https://example.com/failure": 4,
        "https://example.com/sibling": 1,
    }


@pytest.mark.asyncio
async def test_large_scrape_retries_only_the_flaky_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    urls = [f"https://example.com/profile/{index}" for index in range(4_184)]
    flaky_url = urls[2_731]
    calls: dict[str, int] = {}

    async def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode())
        url = body["url"]
        calls[url] = calls.get(url, 0) + 1
        if url == flaky_url and calls[url] < 3:
            raise httpx.ReadError("connection reset", request=req)
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {"markdown": url, "metadata": {"statusCode": 200}},
            },
        )

    source = FirecrawlSource(
        credentials=_creds(),
        config=_scrape_config(seed_items=urls, max_concurrency=32),
    )
    _patch_async_client(monkeypatch, handler)
    _disable_retry_wait(monkeypatch)

    rows = [
        record.data
        async for record in source.streams()[0].read_records(sync_mode=None, stream_state=None)
    ]

    assert len(rows) == len(urls)
    assert [row["url"] for row in rows] == urls
    assert calls[flaky_url] == 3
    assert all(calls[url] == 1 for url in urls if url != flaky_url)


@pytest.mark.parametrize("value", [0, 33, "many"])
def test_scrape_concurrency_rejects_out_of_bounds_values(value: Any) -> None:
    source = FirecrawlSource(
        credentials=_creds(),
        config=_scrape_config(max_concurrency=value),
    )

    with pytest.raises(FirecrawlConfigError, match="max_concurrency"):
        source.streams()


def test_scrape_concurrency_is_exposed_in_connector_spec() -> None:
    schema = FirecrawlSource.spec().config_schema["properties"]["max_concurrency"]

    assert schema["default"] == 8
    assert schema["minimum"] == 1
    assert schema["maximum"] == 32
