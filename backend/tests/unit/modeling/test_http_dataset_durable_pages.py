from __future__ import annotations

import json
import uuid
from dataclasses import replace
from typing import Any, Iterable

import httpx
import pytest

import backend.core.connectors.sources.http_dataset.durable_pages as durable_pages
import backend.core.connectors.sources.http_dataset.source as http_dataset_source
from backend.core.connectors.sources.http_dataset.durable_pages import (
    DurablePageRuntime,
    PageCheckpoint,
)
from backend.core.connectors.sources.http_dataset.records import HttpDatasetDataError
from backend.core.connectors.sources.http_dataset.source import HttpDatasetSource


class MemoryPageRuntime:
    def __init__(self, checkpoint: PageCheckpoint) -> None:
        self.stored = checkpoint
        self.committed_pages: list[list[dict[str, Any]]] = []

    def prepare(self, state: dict[str, Any] | None) -> PageCheckpoint:
        del state
        return self.stored

    def persisted_state(self) -> dict[str, Any]:
        return self.stored.as_state()

    def commit_page(
        self,
        rows: Iterable[dict[str, Any]],
        **position: Any,
    ) -> PageCheckpoint:
        page = list(rows)
        self.committed_pages.append(page)
        self.stored = replace(
            self.stored,
            rows=self.stored.rows + len(page),
            pages=self.stored.pages + (1 if page else 0),
            **position,
        )
        return self.stored


def _checkpoint() -> PageCheckpoint:
    job_id = uuid.uuid4()
    return PageCheckpoint(
        sync_id=uuid.uuid4(),
        started_job_id=job_id,
        last_job_id=job_id,
        plan_fingerprint="plan",
        combination_count=1,
    )


def _source(
    monkeypatch: pytest.MonkeyPatch,
    *,
    max_download_bytes: int = 100_000_000,
) -> HttpDatasetSource:
    monkeypatch.setattr(http_dataset_source, "_public_url", lambda value: value)
    return HttpDatasetSource(
        {},
        {
            "dataset_url": "https://example.test/records",
            "data_format": "json",
            "records_path": "results",
            "output_table_name": "Records",
            "primary_key": ["id"],
            "max_download_bytes": max_download_bytes,
            "pagination": json.dumps(
                {
                    "mode": "cursor",
                    "param": "after",
                    "next_cursor_path": "next",
                    "max_pages": 10,
                }
            ),
        },
    )


async def _drain(
    source: HttpDatasetSource,
    handler: Any,
    *,
    expected_error: type[BaseException] | None = None,
) -> list[dict[str, Any]]:
    transport = httpx.MockTransport(handler)
    real_client = httpx.AsyncClient

    def client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = transport
        return real_client(*args, **kwargs)

    rows: list[dict[str, Any]] = []
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(http_dataset_source.httpx, "AsyncClient", client)
        stream = source.streams()[0]
        if expected_error is None:
            rows = [record.data async for record in stream.read_records("incremental", {})]
        else:
            with pytest.raises(expected_error):
                async for record in stream.read_records("incremental", {}):
                    rows.append(record.data)
    return rows


@pytest.mark.anyio
async def test_rate_limit_keeps_committed_page_and_later_run_resumes_cursor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first_source = _source(monkeypatch)
    runtime = MemoryPageRuntime(_checkpoint())
    first_source._durable_pages = runtime  # type: ignore[assignment]
    first_requests: list[str | None] = []

    def first_handler(request: httpx.Request) -> httpx.Response:
        cursor = request.url.params.get("after")
        first_requests.append(cursor)
        if cursor is None:
            return httpx.Response(200, json={"results": [{"id": "1"}], "next": "cursor-1"})
        return httpx.Response(429, request=request)

    first_rows = await _drain(first_source, first_handler, expected_error=httpx.HTTPStatusError)

    assert first_rows == [{"id": "1"}]
    assert first_requests == [None, "cursor-1"]
    assert runtime.committed_pages == [[{"id": "1"}]]
    assert runtime.stored.next_cursor == "cursor-1"
    assert runtime.stored.next_page_index == 1
    assert runtime.stored.complete is False
    assert first_source._pages == []

    resumed_source = _source(monkeypatch)
    resumed_source._durable_pages = runtime  # type: ignore[assignment]
    resumed_requests: list[str | None] = []

    def resumed_handler(request: httpx.Request) -> httpx.Response:
        resumed_requests.append(request.url.params.get("after"))
        return httpx.Response(200, json={"results": [{"id": "2"}], "next": None})

    resumed_rows = await _drain(resumed_source, resumed_handler)

    assert resumed_rows == [{"id": "2"}]
    assert resumed_requests == ["cursor-1"]
    assert runtime.committed_pages == [[{"id": "1"}], [{"id": "2"}]]
    assert runtime.stored.rows == 2
    assert runtime.stored.pages == 2
    assert runtime.stored.complete is True
    assert resumed_source._pages == []


@pytest.mark.anyio
async def test_each_committed_page_gets_the_full_response_byte_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _source(monkeypatch, max_download_bytes=1_024)
    runtime = MemoryPageRuntime(_checkpoint())
    source._durable_pages = runtime  # type: ignore[assignment]
    payload = "x" * 650

    def handler(request: httpx.Request) -> httpx.Response:
        cursor = request.url.params.get("after")
        if cursor is None:
            return httpx.Response(
                200,
                json={"results": [{"id": "1", "payload": payload}], "next": "cursor-1"},
            )
        return httpx.Response(
            200,
            json={"results": [{"id": "2", "payload": payload}], "next": None},
        )

    rows = await _drain(source, handler)

    assert [row["id"] for row in rows] == ["1", "2"]
    assert runtime.stored.downloaded_bytes > source._max_download_bytes
    assert runtime.stored.complete is True


@pytest.mark.anyio
async def test_one_oversized_page_still_fails_before_it_is_committed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _source(monkeypatch, max_download_bytes=1_024)
    runtime = MemoryPageRuntime(_checkpoint())
    source._durable_pages = runtime  # type: ignore[assignment]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            request=request,
            json={"results": [{"id": "1", "payload": "x" * 1_100}], "next": None},
        )

    await _drain(source, handler, expected_error=HttpDatasetDataError)

    assert runtime.committed_pages == []
    assert runtime.stored.downloaded_bytes == 0


def test_runtime_reuses_incomplete_checkpoint_across_jobs_and_batches_idempotently(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connector = type(
        "Connector",
        (),
        {"id": uuid.uuid4(), "tenant_id": uuid.uuid4(), "project_branch_id": None},
    )()
    runtime = DurablePageRuntime(
        session_factory=lambda: None,  # persistence is replaced below
        connector=connector,
        job_id=uuid.uuid4(),
        stream_name="http_dataset",
        display_name="Records",
        source_path="http_dataset:records",
        key_columns=["id"],
        fingerprint="plan",
        combination_count=1,
        batch_rows=2,
    )
    checkpoint = runtime.prepare({})
    persisted: list[PageCheckpoint] = []

    def persist(candidate: PageCheckpoint) -> None:
        persisted.append(candidate)
        runtime._checkpoint = candidate

    monkeypatch.setattr(runtime, "persist", persist)
    calls: list[dict[str, Any]] = []

    def commit(**kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs)
        return {
            "id": "00000000-0000-0000-0000-000000000001",
            "rows": len(kwargs["rows"]),
            "mode": kwargs["write_mode"],
            "display_name": kwargs["display_name"],
        }

    monkeypatch.setattr(durable_pages, "commit_tabular_table", commit)
    candidate = runtime.commit_page(
        ({"id": str(index)} for index in range(3)),
        downloaded_bytes=300,
        next_combination_index=0,
        next_page_index=1,
        next_cursor="next",
        complete=False,
    )

    assert [call["write_mode"] for call in calls] == ["upsert", "upsert"]
    assert {call["idempotency_scope"] for call in calls} == {str(checkpoint.sync_id)}
    assert candidate.rows == 3
    assert candidate.batches == 2

    reconstructed = DurablePageRuntime(
        session_factory=lambda: None,
        connector=connector,
        job_id=uuid.uuid4(),
        stream_name="http_dataset",
        display_name="Records",
        source_path="http_dataset:records",
        key_columns=["id"],
        fingerprint="plan",
        combination_count=1,
        batch_rows=2,
    )
    resumed = reconstructed.prepare(candidate.as_state())
    assert resumed.sync_id == checkpoint.sync_id
    assert resumed.started_job_id == checkpoint.started_job_id
    assert resumed.last_job_id != checkpoint.last_job_id
    assert resumed.next_cursor == "next"

    completed = replace(candidate, complete=True, next_combination_index=1)
    fresh = reconstructed.prepare(completed.as_state())
    assert fresh.sync_id != checkpoint.sync_id
    assert fresh.rows == 0


def test_batch_size_change_starts_a_new_durable_materialization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = _source(monkeypatch)
    second_config = dict(first.config)
    second_config["materialization_batch_rows"] = 2_000
    second = HttpDatasetSource({}, second_config)

    assert first._durable_plan_fingerprint() != second._durable_plan_fingerprint()


def _buffered_runtime(batch_rows: int) -> DurablePageRuntime:
    connector = type(
        "Connector",
        (),
        {"id": uuid.uuid4(), "tenant_id": uuid.uuid4(), "project_branch_id": None},
    )()
    return DurablePageRuntime(
        session_factory=lambda: None,  # persistence is replaced in tests
        connector=connector,
        job_id=uuid.uuid4(),
        stream_name="http_dataset",
        display_name="Records",
        source_path="http_dataset:records",
        key_columns=["id"],
        fingerprint="plan",
        combination_count=1,
        batch_rows=batch_rows,
    )


def _instrument(
    runtime: DurablePageRuntime,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[list[PageCheckpoint], list[int]]:
    persisted: list[PageCheckpoint] = []
    committed_sizes: list[int] = []

    def persist(candidate: PageCheckpoint) -> None:
        persisted.append(candidate)
        runtime._checkpoint = candidate
        runtime._persisted = candidate

    def commit(**kwargs: Any) -> dict[str, Any]:
        committed_sizes.append(len(kwargs["rows"]))
        return {
            "id": "00000000-0000-0000-0000-000000000001",
            "rows": len(kwargs["rows"]),
            "mode": kwargs["write_mode"],
            "display_name": kwargs["display_name"],
        }

    monkeypatch.setattr(runtime, "persist", persist)
    monkeypatch.setattr(durable_pages, "commit_tabular_table", commit)
    return persisted, committed_sizes


def _page(index: int, size: int) -> list[dict[str, Any]]:
    return [{"id": f"{index}-{offset}"} for offset in range(size)]


def test_pages_buffer_until_batch_rows_then_flush_with_latest_cursor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Five 1000-row pages under batch_rows=5000 produce ONE commit and ONE
    checkpoint persist carrying the fifth page's cursor — not five of each."""
    runtime = _buffered_runtime(batch_rows=5_000)
    runtime.prepare({})
    persisted, committed_sizes = _instrument(runtime, monkeypatch)

    for index in range(5):
        candidate = runtime.commit_page(
            _page(index, 1_000),
            downloaded_bytes=(index + 1) * 100,
            next_combination_index=0,
            next_page_index=index + 1,
            next_cursor=f"cursor-{index + 1}",
            complete=False,
        )
        # Fetch progress is visible in memory after every page.
        assert candidate.rows == (index + 1) * 1_000

    assert committed_sizes == [5_000]
    assert len(persisted) == 1
    assert persisted[0].next_cursor == "cursor-5"
    assert persisted[0].rows == 5_000
    assert persisted[0].pages == 5


def test_completion_flushes_a_partial_buffer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = _buffered_runtime(batch_rows=5_000)
    runtime.prepare({})
    persisted, committed_sizes = _instrument(runtime, monkeypatch)

    runtime.commit_page(
        _page(0, 1_000),
        downloaded_bytes=100,
        next_combination_index=0,
        next_page_index=1,
        next_cursor="cursor-1",
        complete=False,
    )
    final = runtime.commit_page(
        _page(1, 300),
        downloaded_bytes=200,
        next_combination_index=1,
        next_page_index=0,
        next_cursor=None,
        complete=True,
    )

    assert committed_sizes == [1_300]
    assert len(persisted) == 1
    assert final.complete is True
    assert persisted[0].rows == 1_300


def test_persisted_state_never_outruns_the_flushed_cursor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The state exposed to pending_stream_states must be the flushed cursor.

    ``commit_page``'s return value is optimistic while pages sit in the
    buffer; if that candidate reached ``persist_pending_stream_states`` on a
    cancelled run, resume would skip the buffered-but-uncommitted pages.
    """
    runtime = _buffered_runtime(batch_rows=2_000)
    prepared = runtime.prepare({})
    persisted, _ = _instrument(runtime, monkeypatch)

    runtime.commit_page(
        _page(0, 1_000),
        downloaded_bytes=100,
        next_combination_index=0,
        next_page_index=1,
        next_cursor="cursor-1",
        complete=False,
    )
    # Nothing flushed yet: exposed state is still the prepared checkpoint.
    assert runtime.persisted_state() == prepared.as_state()

    runtime.commit_page(
        _page(1, 1_000),
        downloaded_bytes=200,
        next_combination_index=0,
        next_page_index=2,
        next_cursor="cursor-2",
        complete=False,
    )
    assert runtime.persisted_state() == persisted[0].as_state()

    runtime.commit_page(
        _page(2, 500),
        downloaded_bytes=300,
        next_combination_index=0,
        next_page_index=3,
        next_cursor="cursor-3",
        complete=False,
    )
    # The third page is buffered; exposed state still points at page two.
    assert runtime.persisted_state() == persisted[0].as_state()
    assert persisted[0].next_cursor == "cursor-2"


def test_crash_mid_buffer_resumes_from_last_flushed_cursor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A worker death between flushes loses no committed data: the durable
    state still points at the last flushed page, so the resume re-fetches
    only the buffered pages and idempotent upserts absorb the overlap."""
    runtime = _buffered_runtime(batch_rows=2_000)
    checkpoint = runtime.prepare({})
    persisted, committed_sizes = _instrument(runtime, monkeypatch)

    # Two pages flush (2000 rows), a third stays buffered, then the worker
    # "dies" — nothing else persists.
    for index in range(3):
        runtime.commit_page(
            _page(index, 1_000),
            downloaded_bytes=(index + 1) * 100,
            next_combination_index=0,
            next_page_index=index + 1,
            next_cursor=f"cursor-{index + 1}",
            complete=False,
        )
    assert committed_sizes == [2_000]
    assert len(persisted) == 1

    resumed_runtime = _buffered_runtime(batch_rows=2_000)
    resumed = resumed_runtime.prepare(persisted[0].as_state())
    assert resumed.sync_id == checkpoint.sync_id
    assert resumed.next_cursor == "cursor-2"  # third page will be re-fetched
    assert resumed.rows == 2_000
    monkeypatch.setattr(
        resumed_runtime, "_load_checkpoint", lambda: persisted[0]
    )
    assert resumed_runtime.reconcile_progress((3_000, 0, 0, 3_000)) == (
        2_000,
        0,
        0,
        2_000,
    )
