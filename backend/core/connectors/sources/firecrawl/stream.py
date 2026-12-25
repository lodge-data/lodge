"""Stream implementation for Firecrawl connector rows."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any, AsyncIterator, ClassVar, Optional, cast

import httpx

from backend.core.connectors.sources.base import StateMode, Stream, StreamRecord, SyncMode
from backend.core.connectors.sources.firecrawl.config import (
    _DEFAULT_SCRAPE_CONCURRENCY,
    _MAX_SCRAPE_CONCURRENCY,
    _MIN_SCRAPE_CONCURRENCY,
    OPERATION_CRAWL,
    OPERATION_EXTRACT,
    OPERATION_MAP,
    OPERATION_SCRAPE,
    OPERATION_SEARCH,
    FirecrawlConfigError,
    _coerce_bounded_int,
    _is_firecrawl_error_row,
    _short_item,
    _summarize_error_rows,
    firecrawl_http_timeout,
)
from backend.core.connectors.sources.firecrawl.durable_scrape import (
    DURABLE_SCRAPE_BATCH_ITEMS,
    ScrapeCheckpoint,
)
from backend.core.connectors.sources.firecrawl.request_operations import (
    firecrawl_async_transport,
)
from backend.core.connectors.sources.firecrawl.structured_extraction import (
    refuse_platform_extraction,
)

if TYPE_CHECKING:
    from backend.core.connectors.sources.firecrawl.source import FirecrawlSource

logger = logging.getLogger(__name__)


class FirecrawlStream(Stream):
    """One stream per source, operation-aware.

    Dispatches each item through the operation-specific source method
    and accumulates every emitted row so ``finalize_sync`` can commit
    the batch as a single DataTable transaction.
    """

    state_mode: ClassVar[StateMode] = "internal"

    def __init__(self, *, source: FirecrawlSource) -> None:
        self._source = source
        self.name = source._output_table_name  # type: ignore[misc]
        self.primary_key = source._key_columns  # type: ignore[misc]
        self.cursor_field = None  # type: ignore[misc]
        self.emit_documents = False  # type: ignore[misc]
        self._scrape_concurrency = _coerce_bounded_int(
            source.config.get("max_concurrency"),
            field="max_concurrency",
            default=_DEFAULT_SCRAPE_CONCURRENCY,
            minimum=_MIN_SCRAPE_CONCURRENCY,
            maximum=_MAX_SCRAPE_CONCURRENCY,
        )
        self._checkpoint_state: dict[str, Any] = {}

    def get_updated_state(
        self,
        current_state: Optional[dict[str, Any]],
        latest_record: dict[str, Any],
    ) -> dict[str, Any]:
        del latest_record
        return dict(self._checkpoint_state or current_state or {})

    async def _request_item(
        self,
        client: httpx.AsyncClient,
        item: str,
    ) -> list[dict[str, Any]]:
        op = self._source._operation
        if op == OPERATION_SCRAPE:
            return [await self._source._scrape_one(client, item)]
        if op == OPERATION_EXTRACT:
            return await self._source._extract_one(client, item)
        if op == OPERATION_SEARCH:
            return await self._source._search_one(client, item)
        if op == OPERATION_MAP:
            return await self._source._map_one(client, item)
        if op == OPERATION_CRAWL:
            return await self._source._crawl_one(client, item)
        raise FirecrawlConfigError(f"Unknown operation {op!r}")

    async def _request_batch(
        self,
        client: httpx.AsyncClient,
        items: list[str],
    ) -> list[list[dict[str, Any]]]:
        outcomes = await asyncio.gather(
            *(self._request_item(client, item) for item in items),
            return_exceptions=True,
        )
        for outcome in outcomes:
            if isinstance(outcome, BaseException):
                raise outcome
        return cast(list[list[dict[str, Any]]], outcomes)

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[StreamRecord]:
        del sync_mode
        items = self._source._resolve_items()
        if not items:
            logger.warning(
                "Firecrawl: no items resolved for stream=%s (operation=%s seed_mode=%s); "
                "nothing to do",
                self.name,
                self._source._operation,
                self._source._seed_mode,
            )
            return

        op = self._source._operation
        if op == OPERATION_EXTRACT:
            await refuse_platform_extraction(self._source)
        durable_scrape = self._source._durable_scrape
        checkpoint: ScrapeCheckpoint | None = None
        start_index = 0
        if durable_scrape is not None:
            checkpoint = durable_scrape.prepare(items, stream_state)
            self._checkpoint_state = checkpoint.as_state()
            start_index = checkpoint.next_item_index
        concurrency = self._scrape_concurrency if op == OPERATION_SCRAPE else 1
        async with httpx.AsyncClient(
            timeout=firecrawl_http_timeout(self._source._timeout_seconds),
            headers=self._source._auth_headers(),
            transport=firecrawl_async_transport(max_connections=concurrency),
        ) as client:
            emitted_count = checkpoint.emitted_rows if checkpoint else 0
            successful_count = checkpoint.successful_rows if checkpoint else 0
            error_rows: list[dict[str, Any]] = []
            error_count = checkpoint.error_rows if checkpoint else 0
            pending_rows: list[dict[str, Any]] = []
            total_items = len(items)
            for batch_start in range(start_index, total_items, concurrency):
                batch = items[batch_start : batch_start + concurrency]
                batch_end = batch_start + len(batch)
                self._source._emit_progress(
                    phase=f"firecrawl_{op}",
                    phase_label="Firecrawl request",
                    message=(
                        f"{op} {batch_start + 1}-{batch_end}/{total_items} "
                        f"({len(batch)} request(s))"
                    ),
                    current=batch_start,
                    total=total_items,
                    item_current=batch_start + 1,
                    item_total=total_items,
                    rows_emitted=emitted_count,
                    successful_rows=successful_count,
                    error_rows=error_count,
                )
                batch_results = await self._request_batch(client, batch)

                for batch_offset, (item, rows) in enumerate(zip(batch, batch_results)):
                    item_number = batch_start + batch_offset + 1
                    for row in rows:
                        emitted_count += 1
                        if _is_firecrawl_error_row(row):
                            if successful_count == 0:
                                error_rows.append(row)
                            error_count += 1
                        else:
                            successful_count += 1
                            error_rows.clear()
                        if durable_scrape is None:
                            self._source._accumulator.append(row)
                            yield StreamRecord(data=row, file_info=None)
                        else:
                            pending_rows.append(row)

                    self._source._emit_progress(
                        phase=f"firecrawl_{op}",
                        phase_label="Firecrawl request",
                        message=(
                            f"{op} {item_number}/{total_items} finished: "
                            f"{len(rows)} row(s) for {_short_item(item)}"
                        ),
                        current=item_number,
                        total=total_items,
                        item_current=item_number,
                        item_total=total_items,
                        rows_emitted=emitted_count,
                        successful_rows=successful_count,
                        error_rows=error_count,
                    )

                cancel_requested = self._source._cancel_requested()
                should_flush = (
                    len(pending_rows) >= DURABLE_SCRAPE_BATCH_ITEMS
                    or batch_end == total_items
                    or cancel_requested
                )
                if durable_scrape is not None and should_flush and successful_count > 0:
                    table = durable_scrape.commit_rows(
                        pending_rows,
                        final_batch=batch_end == total_items,
                    )
                    candidate = durable_scrape.candidate_checkpoint(
                        next_item_index=batch_end,
                        emitted_rows=emitted_count,
                        successful_rows=successful_count,
                        error_rows=error_count,
                        table_summary=table,
                    )
                    self._checkpoint_state = candidate.as_state()
                    for row in pending_rows:
                        yield StreamRecord(data=row, file_info=None)
                    durable_scrape.persist(candidate)
                    pending_rows = []

                if cancel_requested and durable_scrape is not None and successful_count == 0:
                    from backend.core.connectors.runtime import SyncCancelledError

                    raise SyncCancelledError(processed_so_far=0)

            if emitted_count > 0 and successful_count == 0:
                summary = _summarize_error_rows(error_rows)
                self._source._accumulator.clear()
                raise FirecrawlConfigError(
                    f"Firecrawl returned an error for every requested item: {summary}"
                )
