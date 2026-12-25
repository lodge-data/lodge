"""Regression tests for restart-safe Firecrawl scrape materialization."""

from __future__ import annotations

import json
import uuid
from dataclasses import replace
from typing import Any

import httpx
import pytest

from backend.core.connectors.sources.firecrawl import FirecrawlConfigError, FirecrawlSource
from backend.core.connectors.sources.firecrawl.durable_scrape import (
    DURABLE_SCRAPE_BATCH_ITEMS,
    ScrapeCheckpoint,
    fingerprint_items,
)

pytestmark = pytest.mark.unit


class _Runtime:
    def __init__(self, checkpoint: ScrapeCheckpoint) -> None:
        self.checkpoint = checkpoint
        self.commits: list[list[dict[str, Any]]] = []
        self.persisted: list[ScrapeCheckpoint] = []

    def prepare(self, items, stream_state) -> ScrapeCheckpoint:
        del items, stream_state
        return self.checkpoint

    def commit_rows(self, rows, *, final_batch: bool) -> dict[str, Any]:
        del final_batch
        self.commits.append(list(rows))
        return {"id": "table-id"}

    def candidate_checkpoint(self, **kwargs) -> ScrapeCheckpoint:
        return replace(
            self.checkpoint,
            next_item_index=kwargs["next_item_index"],
            emitted_rows=kwargs["emitted_rows"],
            successful_rows=kwargs["successful_rows"],
            error_rows=kwargs["error_rows"],
            table_id=kwargs["table_summary"]["id"],
            batches=self.checkpoint.batches + 1,
        )

    def persist(self, checkpoint: ScrapeCheckpoint) -> None:
        self.persisted.append(checkpoint)
        self.checkpoint = checkpoint


def _source(items: list[str]) -> FirecrawlSource:
    return FirecrawlSource(
        credentials={"api_key": "test-key"},
        config={
            "operation": "scrape",
            "seed_mode": "list",
            "seed_items": items,
            "max_concurrency": 8,
        },
    )


def _patch_client(monkeypatch: pytest.MonkeyPatch, calls: list[str]) -> None:
    real_client = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        url = json.loads(request.content.decode())["url"]
        calls.append(url)
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {
                    "markdown": f"# {url}",
                    "metadata": {"statusCode": 200},
                },
            },
        )

    transport = httpx.MockTransport(handler)

    def factory(*args, **kwargs):
        kwargs["transport"] = transport
        return real_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", factory)


@pytest.mark.asyncio
async def test_durable_scrape_commits_bounded_batches_before_advancing_cursor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    items = [f"https://example.com/{index}" for index in range(65)]
    checkpoint = ScrapeCheckpoint(
        job_id=uuid.uuid4(),
        items_fingerprint=fingerprint_items(items),
        total_items=len(items),
    )
    runtime = _Runtime(checkpoint)
    source = _source(items)
    source._durable_scrape = runtime  # type: ignore[assignment]
    calls: list[str] = []
    _patch_client(monkeypatch, calls)

    stream = source.streams()[0]
    records = stream.read_records(sync_mode=None, stream_state=None)
    first = await anext(records)

    assert first.data["url"] == items[0]
    assert [len(batch) for batch in runtime.commits] == [32]
    assert runtime.persisted == []

    remaining = [record async for record in records]
    assert len(remaining) == 64
    assert calls == items
    assert [len(batch) for batch in runtime.commits] == [32, 32, 1]
    assert [state.next_item_index for state in runtime.persisted] == [32, 64, 65]
    assert source._accumulator == []


@pytest.mark.asyncio
async def test_durable_scrape_resumes_after_last_checkpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    items = [f"https://example.com/{index}" for index in range(40)]
    checkpoint = ScrapeCheckpoint(
        job_id=uuid.uuid4(),
        items_fingerprint=fingerprint_items(items),
        total_items=len(items),
        next_item_index=32,
        emitted_rows=32,
        successful_rows=32,
        table_id="table-id",
        batches=1,
    )
    runtime = _Runtime(checkpoint)
    source = _source(items)
    source._durable_scrape = runtime  # type: ignore[assignment]
    calls: list[str] = []
    _patch_client(monkeypatch, calls)

    rows = [
        record.data
        async for record in source.streams()[0].read_records(
            sync_mode=None,
            stream_state=checkpoint.as_state(),
        )
    ]

    assert [row["url"] for row in rows] == items[32:]
    assert calls == items[32:]
    assert runtime.persisted[-1].next_item_index == 40
    assert runtime.persisted[-1].emitted_rows == 40


@pytest.mark.asyncio
async def test_durable_scrape_does_not_publish_an_all_error_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    items = ["https://bad.example/a", "https://bad.example/b"]
    checkpoint = ScrapeCheckpoint(
        job_id=uuid.uuid4(),
        items_fingerprint=fingerprint_items(items),
        total_items=len(items),
    )
    runtime = _Runtime(checkpoint)
    source = _source(items)
    source._durable_scrape = runtime  # type: ignore[assignment]
    real_client = httpx.AsyncClient
    transport = httpx.MockTransport(
        lambda _request: httpx.Response(500, text="upstream unavailable")
    )

    def factory(*args, **kwargs):
        kwargs["transport"] = transport
        return real_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", factory)

    with pytest.raises(FirecrawlConfigError, match="every requested item"):
        [
            record
            async for record in source.streams()[0].read_records(
                sync_mode=None,
                stream_state=None,
            )
        ]
    assert runtime.commits == []
    assert runtime.persisted == []


def test_checkpoint_rejects_another_job_or_changed_seed_order() -> None:
    job_id = uuid.uuid4()
    items = ["https://example.com/a", "https://example.com/b"]
    checkpoint = ScrapeCheckpoint(
        job_id=job_id,
        items_fingerprint=fingerprint_items(items),
        total_items=2,
        next_item_index=1,
        emitted_rows=1,
        successful_rows=1,
    )

    assert (
        ScrapeCheckpoint.from_state(
            checkpoint.as_state(),
            job_id=uuid.uuid4(),
            items_fingerprint=fingerprint_items(items),
            total_items=2,
        )
        is None
    )
    assert (
        ScrapeCheckpoint.from_state(
            checkpoint.as_state(),
            job_id=job_id,
            items_fingerprint=fingerprint_items(list(reversed(items))),
            total_items=2,
        )
        is None
    )


def test_durable_batch_size_bounds_restart_replay() -> None:
    assert DURABLE_SCRAPE_BATCH_ITEMS == 32
