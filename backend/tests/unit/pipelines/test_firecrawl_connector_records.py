"""Unit tests for the Firecrawl connector source."""

# ruff: noqa: F403,F405,I001

from __future__ import annotations

from backend.tests.unit.pipelines.firecrawl_connector_helpers import *  # noqa: F403


@pytest.mark.asyncio
async def test_scrape_read_records_happy_path(monkeypatch: pytest.MonkeyPatch) -> None:
    src = FirecrawlSource(
        credentials=_creds(),
        config=_scrape_config(seed_items=["https://example.com/x", "https://example.com/y"]),
    )

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode())
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {
                    "markdown": f"# md for {body['url']}",
                    "metadata": {"title": f"t-{body['url']}", "statusCode": 200},
                },
            },
        )

    _patch_async_client(monkeypatch, handler)
    stream = src.streams()[0]
    rows = [r.data async for r in stream.read_records(sync_mode=None, stream_state=None)]
    assert len(rows) == 2
    assert all(r["status"] == "ok" for r in rows)
    assert rows[0]["markdown"].startswith("# md for")
    assert len(src._accumulator) == 2


@pytest.mark.asyncio
async def test_scrape_server_error_isolated_to_failing_item(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    src = FirecrawlSource(
        credentials=_creds(),
        config=_scrape_config(seed_items=["https://bad.example", "https://good.example"]),
    )

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode())
        if body["url"] == "https://bad.example":
            return httpx.Response(500, text="site scrape failed")
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {"markdown": "# good", "metadata": {"statusCode": 200}},
            },
        )

    _patch_async_client(monkeypatch, handler)
    stream = src.streams()[0]
    rows = [r.data async for r in stream.read_records(sync_mode=None, stream_state=None)]

    assert [row["status"] for row in rows] == ["error", "ok"]
    assert rows[0]["status_code"] == 500
    assert "site scrape failed" in rows[0]["error"]
    assert rows[1]["markdown"] == "# good"
    assert len(src._accumulator) == 2


@pytest.mark.asyncio
async def test_search_read_records_yields_one_row_per_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    src = FirecrawlSource(
        credentials=_creds(),
        config=_search_config(seed_items=["claude"], search_limit=3),
    )

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode())
        assert body["query"] == "claude"
        assert body["limit"] == 3
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": [
                    {"url": f"https://r{i}.com", "title": f"t{i}", "description": f"d{i}"}
                    for i in range(3)
                ],
            },
        )

    _patch_async_client(monkeypatch, handler)
    stream = src.streams()[0]
    rows = [r.data async for r in stream.read_records(sync_mode=None, stream_state=None)]
    assert [r["rank"] for r in rows] == [1, 2, 3]
    assert all(r["query"] == "claude" for r in rows)
    assert all(r["status"] == "ok" for r in rows)
    assert rows[0]["url"] == "https://r0.com"


@pytest.mark.asyncio
async def test_search_inline_scrape_includes_markdown(monkeypatch: pytest.MonkeyPatch) -> None:
    src = FirecrawlSource(
        credentials=_creds(),
        config=_search_config(seed_items=["claude"], scrape_search_results=True),
    )

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode())
        assert "scrapeOptions" in body
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": [{"url": "https://r0.com", "title": "t0", "markdown": "# r0"}],
            },
        )

    _patch_async_client(monkeypatch, handler)
    stream = src.streams()[0]
    rows = [r.data async for r in stream.read_records(sync_mode=None, stream_state=None)]
    assert rows[0]["markdown"] == "# r0"


@pytest.mark.asyncio
async def test_search_partial_failure_surfaces_as_error_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    src = FirecrawlSource(
        credentials=_creds(),
        config=_search_config(seed_items=["bad query", "good query"]),
    )

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode())
        if body["query"] == "bad query":
            return httpx.Response(200, json={"success": False, "error": "rate limited"})
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": [{"url": "https://good.example", "title": "good"}],
            },
        )

    _patch_async_client(monkeypatch, handler)
    stream = src.streams()[0]
    rows = [r.data async for r in stream.read_records(sync_mode=None, stream_state=None)]
    assert [row["status"] for row in rows] == ["error", "ok"]
    assert "rate limited" in rows[0]["error"]
    assert rows[1]["url"] == "https://good.example"


@pytest.mark.asyncio
async def test_search_server_error_isolated_to_failing_query(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    src = FirecrawlSource(
        credentials=_creds(),
        config=_search_config(seed_items=["bad query", "good query"]),
    )

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode())
        if body["query"] == "bad query":
            return httpx.Response(503, text="search unavailable")
        return httpx.Response(
            200,
            json={"success": True, "data": [{"url": "https://good.example"}]},
        )

    _patch_async_client(monkeypatch, handler)
    rows = [
        record.data
        async for record in src.streams()[0].read_records(
            sync_mode=None,
            stream_state=None,
        )
    ]

    assert [row["status"] for row in rows] == ["error", "ok"]
    assert "HTTP 503" in rows[0]["error"]


@pytest.mark.asyncio
async def test_search_all_failures_abort_sync(monkeypatch: pytest.MonkeyPatch) -> None:
    src = FirecrawlSource(
        credentials=_creds(),
        config=_search_config(seed_items=["bad query"]),
    )

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"success": False, "error": "rate limited"})

    _patch_async_client(monkeypatch, handler)
    stream = src.streams()[0]
    with pytest.raises(FirecrawlConfigError, match="every requested item"):
        [r.data async for r in stream.read_records(sync_mode=None, stream_state=None)]
    assert src._accumulator == []


@pytest.mark.asyncio
async def test_search_network_failure_aborts_without_error_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    src = FirecrawlSource(
        credentials=_creds(),
        config=_search_config(seed_items=["first", "second"]),
    )
    calls = {"count": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        raise httpx.ConnectError("connection refused", request=req)

    _patch_async_client(monkeypatch, handler)
    stream = src.streams()[0]
    with pytest.raises(httpx.ConnectError, match="connection refused"):
        [r.data async for r in stream.read_records(sync_mode=None, stream_state=None)]
    assert calls["count"] == 1
    assert src._accumulator == []


@pytest.mark.asyncio
async def test_map_read_records_yields_one_row_per_link(monkeypatch: pytest.MonkeyPatch) -> None:
    src = FirecrawlSource(credentials=_creds(), config=_map_config())

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode())
        assert body["url"] == "https://example.com"
        return httpx.Response(
            200,
            json={
                "success": True,
                "links": [
                    "https://example.com/a",
                    "https://example.com/b",
                    "https://example.com/c",
                    "https://example.com/a",  # duplicate -- should be deduped
                ],
            },
        )

    _patch_async_client(monkeypatch, handler)
    stream = src.streams()[0]
    rows = [r.data async for r in stream.read_records(sync_mode=None, stream_state=None)]
    assert [r["found_url"] for r in rows] == [
        "https://example.com/a",
        "https://example.com/b",
        "https://example.com/c",
    ]
    assert all(r["source_url"] == "https://example.com" for r in rows)


@pytest.mark.asyncio
async def test_map_server_error_isolated_to_failing_site(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    src = FirecrawlSource(
        credentials=_creds(),
        config=_map_config(seed_items=["https://bad.example", "https://good.example"]),
    )

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode())
        if body["url"] == "https://bad.example":
            return httpx.Response(500, text="map failed")
        return httpx.Response(200, json={"success": True, "links": ["https://good.example/a"]})

    _patch_async_client(monkeypatch, handler)
    rows = [
        record.data
        async for record in src.streams()[0].read_records(
            sync_mode=None,
            stream_state=None,
        )
    ]

    assert [row["status"] for row in rows] == ["error", "ok"]
    assert "HTTP 500" in rows[0]["error"]


@pytest.mark.asyncio
async def test_crawl_read_records_polls_until_completed(monkeypatch: pytest.MonkeyPatch) -> None:
    """First poll returns ``scraping``, second returns ``completed`` with
    two pages. The loop must visit both states and yield two rows."""
    src = FirecrawlSource(credentials=_creds(), config=_crawl_config())

    async def _noop_sleep(*_a: Any, **_kw: Any) -> None:
        return None

    monkeypatch.setattr(asyncio, "sleep", _noop_sleep)

    state = {"polls": 0, "submitted": False}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST" and req.url.path == "/v1/crawl":
            state["submitted"] = True
            return httpx.Response(200, json={"success": True, "id": "crawljob-1"})
        if req.method == "GET" and req.url.path.startswith("/v1/crawl/"):
            state["polls"] += 1
            if state["polls"] == 1:
                return httpx.Response(
                    200,
                    json={"status": "scraping", "completed": 1, "total": 2},
                )
            return httpx.Response(
                200,
                json={
                    "status": "completed",
                    "completed": 2,
                    "total": 2,
                    "data": [
                        {
                            "markdown": "# p1",
                            "metadata": {
                                "sourceURL": "https://example.com/a",
                                "title": "a",
                                "statusCode": 200,
                            },
                        },
                        {
                            "markdown": "# p2",
                            "metadata": {
                                "sourceURL": "https://example.com/b",
                                "title": "b",
                                "statusCode": 200,
                            },
                        },
                    ],
                },
            )
        raise AssertionError(f"unexpected request {req.method} {req.url}")

    _patch_async_client(monkeypatch, handler)
    stream = src.streams()[0]
    rows = [r.data async for r in stream.read_records(sync_mode=None, stream_state=None)]
    assert state["submitted"] is True
    assert state["polls"] == 2
    assert [r["url"] for r in rows] == [
        "https://example.com/a",
        "https://example.com/b",
    ]
    assert all(r["crawl_source_url"] == "https://example.com" for r in rows)
    assert all(r["status"] == "ok" for r in rows)
    assert all(r["crawl_id"] == "crawljob-1" for r in rows)
    assert rows[0]["markdown"] == "# p1"


@pytest.mark.asyncio
async def test_crawl_emits_partial_row_on_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    """If the crawl never reaches ``completed`` before the configured
    wait cap, completed pages still materialize and a ``status="partial"``
    row records the crawl id."""
    src = FirecrawlSource(
        credentials=_creds(),
        config=_crawl_config(crawl_max_wait_seconds=30, crawl_poll_interval_seconds=1),
    )

    async def _noop_sleep(*_a: Any, **_kw: Any) -> None:
        return None

    monkeypatch.setattr(asyncio, "sleep", _noop_sleep)

    fake_now = {"t": 1000.0}

    class FakeLoop:
        def time(self) -> float:
            return fake_now["t"]

    monkeypatch.setattr(asyncio, "get_event_loop", lambda: FakeLoop())

    state = {"polls": 0}
    # Firecrawl's /v1/crawl/{id} returns cumulative ``data`` on every
    # poll; subsequent polls only add new pages. Mirror that here so
    # the timeout path keeps the pages already scraped.
    cumulative = [
        {
            "markdown": "# p1",
            "metadata": {
                "sourceURL": "https://example.com/a",
                "title": "a",
                "statusCode": 200,
            },
        }
    ]

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST" and req.url.path == "/v1/crawl":
            return httpx.Response(200, json={"success": True, "id": "crawljob-2"})
        state["polls"] += 1
        if state["polls"] == 1:
            return httpx.Response(
                200,
                json={"status": "scraping", "completed": 1, "data": cumulative},
            )
        # Bump clock so the deadline check fires on this poll
        fake_now["t"] += 999
        return httpx.Response(
            200,
            json={"status": "scraping", "completed": 1, "data": cumulative},
        )

    _patch_async_client(monkeypatch, handler)
    stream = src.streams()[0]
    rows = [r.data async for r in stream.read_records(sync_mode=None, stream_state=None)]
    statuses = [r["status"] for r in rows]
    assert "ok" in statuses
    assert "partial" in statuses
    partial = next(r for r in rows if r["status"] == "partial")
    assert partial["crawl_id"] == "crawljob-2"
    assert "did not finish" in partial["error"]


@pytest.mark.asyncio
async def test_crawl_submit_failure_aborts_sync(monkeypatch: pytest.MonkeyPatch) -> None:
    src = FirecrawlSource(credentials=_creds(), config=_crawl_config())

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST" and req.url.path == "/v1/crawl":
            return httpx.Response(200, json={"success": False, "error": "bad url"})
        raise AssertionError("should not poll if submit failed")

    _patch_async_client(monkeypatch, handler)
    stream = src.streams()[0]
    with pytest.raises(FirecrawlConfigError, match="bad url"):
        [r.data async for r in stream.read_records(sync_mode=None, stream_state=None)]


@pytest.mark.asyncio
async def test_crawl_server_error_isolated_to_failing_site(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    src = FirecrawlSource(
        credentials=_creds(),
        config=_crawl_config(seed_items=["https://bad.example", "https://good.example"]),
    )

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST":
            body = json.loads(req.content.decode())
            if body["url"] == "https://bad.example":
                return httpx.Response(500, text="crawl failed")
            return httpx.Response(200, json={"success": True, "id": "good-crawl"})
        return httpx.Response(
            200,
            json={
                "status": "completed",
                "completed": 1,
                "data": [
                    {
                        "markdown": "# good",
                        "metadata": {
                            "sourceURL": "https://good.example/a",
                            "statusCode": 200,
                        },
                    }
                ],
            },
        )

    _patch_async_client(monkeypatch, handler)
    rows = [
        record.data
        async for record in src.streams()[0].read_records(
            sync_mode=None,
            stream_state=None,
        )
    ]

    assert [row["status"] for row in rows] == ["error", "ok"]
    assert "HTTP 500" in rows[0]["error"]
    assert rows[1]["crawl_id"] == "good-crawl"
