"""Durable, bounded stream for adaptive page retrieval."""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from typing import TYPE_CHECKING, Any, AsyncIterator, Optional
from urllib.parse import urlsplit

import httpx

from backend.core.connectors.sources.base import Stream, StreamRecord, SyncMode
from backend.core.connectors.sources.firecrawl.config import firecrawl_http_timeout
from backend.core.connectors.sources.firecrawl.request_operations import (
    firecrawl_async_transport,
)
from backend.core.connectors.sources.web_pages.config import WebPagesConfigError
from backend.core.connectors.sources.web_pages.fetch import (
    NativeFetchError,
    error_row,
    fetch_firecrawl,
    fetch_native,
    native_row,
)
from backend.core.connectors.sources.web_pages.items import WebPageItem

if TYPE_CHECKING:
    from backend.core.connectors.sources.web_pages.source import WebPagesSource

CHECKPOINT_KEY = "web_pages_fetch"
logger = logging.getLogger(__name__)

BATCH_ROWS = 32
# Pages range from a few KB to several MB, so a batch is also bounded by size:
# 32 heavy pages held several hundred MB while they were written.
BATCH_CHARS = 32_000_000


class WebPagesStream(Stream):
    state_mode = "internal"
    cursor_field = None
    emit_documents = False

    def __init__(self, *, source: WebPagesSource) -> None:
        self._source = source
        self.name = source._output_table_name  # type: ignore[misc]
        self.primary_key = ["url"]  # type: ignore[misc]
        self._checkpoint_state: dict[str, Any] = {}
        self._host_semaphores: defaultdict[str, asyncio.Semaphore] = defaultdict(
            lambda: asyncio.Semaphore(source._max_host_concurrency)
        )

    def get_updated_state(
        self, current_state: Optional[dict[str, Any]], latest_record: dict[str, Any]
    ) -> dict[str, Any]:
        del latest_record
        return dict(self._checkpoint_state or current_state or {})

    async def _fetch_one(
        self,
        native_client: httpx.AsyncClient,
        firecrawl_client: httpx.AsyncClient,
        item: WebPageItem,
    ) -> dict[str, Any]:
        host = urlsplit(item.url).netloc.lower()
        async with self._host_semaphores[host]:
            force_firecrawl = self._source._strategy == "firecrawl_only" or (
                self._source._strategy == "automatic" and item.preferred_method == "firecrawl"
            )
            if not force_firecrawl:
                try:
                    page = await fetch_native(self._source, native_client, item.url)
                    return native_row(page, input_metadata=item.input_metadata)
                except NativeFetchError as exc:
                    if self._source._strategy == "http_only" or exc.fallback_reason is None:
                        return error_row(
                            item.url,
                            input_metadata=item.input_metadata,
                            error=str(exc),
                        )
                    fallback_reason = exc.fallback_reason
                except WebPagesConfigError as exc:
                    return error_row(
                        item.url,
                        input_metadata=item.input_metadata,
                        error=str(exc),
                    )
                except Exception as exc:
                    if self._source._strategy == "http_only":
                        return error_row(
                            item.url,
                            input_metadata=item.input_metadata,
                            error=f"Native page processing failed: {type(exc).__name__}: {exc}",
                        )
                    fallback_reason = "native_processing_failed"
            else:
                fallback_reason = (
                    "known_browser_required"
                    if item.preferred_method == "firecrawl"
                    else "firecrawl_only"
                )
            try:
                return await fetch_firecrawl(
                    self._source,
                    firecrawl_client,
                    url=item.url,
                    input_metadata=item.input_metadata,
                    fallback_reason=fallback_reason,
                )
            except Exception as exc:
                return error_row(
                    item.url,
                    input_metadata=item.input_metadata,
                    error=f"Firecrawl retrieval failed: {type(exc).__name__}: {exc}",
                    fallback_reason=fallback_reason,
                )

    async def read_records(
        self, sync_mode: SyncMode, stream_state: Optional[dict[str, Any]] = None
    ) -> AsyncIterator[StreamRecord]:
        del sync_mode
        items = self._source._resolve_items()
        if not items:
            return
        durable = self._source._durable
        if durable is None:
            raise RuntimeError("Web Pages sync job was not bound")
        urls = [item.url for item in items]
        checkpoint = durable.prepare(urls, stream_state)
        self._checkpoint_state = checkpoint.as_state(checkpoint_key=CHECKPOINT_KEY)
        emitted = checkpoint.emitted_rows
        successes = checkpoint.successful_rows
        errors = checkpoint.error_rows
        pending: list[dict[str, Any]] = []
        # content_hash -> the first URL that produced it, for this run.
        #
        # A crawl that requests N distinct URLs and gets back one body has not
        # fetched N pages; it has fetched one page N times, and every consumer
        # downstream will read that as N real observations. On the corpus that
        # exposed this, 37 of 97 hosts returned byte-identical content to more
        # than one URL and 32% of all pages were exact duplicates -- one hash
        # covered 15 different season URLs -- because a path segment the site
        # did not recognise was silently ignored rather than 404ing.
        #
        # The hash was already computed for every page. Nothing compared them.
        #
        # In-memory, so a resumed run starts detection over. That is deliberate:
        # persisting a hash per fetched page would grow checkpoint state without
        # bound, and this is a data-quality signal rather than a dedup index.
        seen_hashes: dict[str, str] = {}
        duplicate_rows = 0
        headers = {
            "User-Agent": "Lodge-WebPages/1.0 (+https://lodgeplatform.com)",
            "Accept": (
                "text/html,application/xhtml+xml,application/xml;q=0.9,text/plain;q=0.8,*/*;q=0.1"
            ),
        }
        limits = httpx.Limits(
            max_connections=self._source._max_concurrency,
            max_keepalive_connections=self._source._max_concurrency,
        )
        from lodge_egress import AsyncGuardedTransport

        async with (
            httpx.AsyncClient(
                timeout=self._source._timeout_seconds,
                headers=headers,
                transport=AsyncGuardedTransport(limits=limits),
                follow_redirects=False,
                trust_env=False,
            ) as native_client,
            httpx.AsyncClient(
                timeout=firecrawl_http_timeout(self._source._timeout_seconds),
                headers=self._source._firecrawl_headers(),
                transport=firecrawl_async_transport(max_connections=self._source._max_concurrency),
            ) as firecrawl_client,
        ):
            for start in range(
                checkpoint.next_item_index,
                len(items),
                self._source._max_concurrency,
            ):
                batch = items[start : start + self._source._max_concurrency]
                self._source._emit_progress(
                    phase="web_pages_fetch",
                    phase_label="Fetch web pages",
                    message=f"Fetching {start + 1}-{start + len(batch)}/{len(items)}",
                    current=start,
                    total=len(items),
                    rows_emitted=emitted,
                    successful_rows=successes,
                    error_rows=errors,
                )
                rows = await asyncio.gather(
                    *(self._fetch_one(native_client, firecrawl_client, item) for item in batch)
                )
                for row in rows:
                    digest = row.get("content_hash")
                    if not digest or row.get("status") != "ok":
                        continue
                    first = seen_hashes.setdefault(digest, row["requested_url"])
                    if first != row["requested_url"]:
                        row["duplicate_of_url"] = first
                        duplicate_rows += 1
                pending.extend(rows)
                emitted += len(rows)
                successes += sum(row["status"] == "ok" for row in rows)
                errors += sum(row["status"] != "ok" for row in rows)
                end = start + len(batch)
                cancelled = self._source._cancel_requested()
                pending_chars = sum(len(row.get("html") or "") for row in pending)
                full = len(pending) >= BATCH_ROWS or pending_chars >= BATCH_CHARS
                if full or end == len(items) or cancelled:
                    table = durable.commit_rows(pending, final_batch=end == len(items))
                    candidate = durable.candidate_checkpoint(
                        next_item_index=end,
                        emitted_rows=emitted,
                        successful_rows=successes,
                        error_rows=errors,
                        table_summary=table,
                    )
                    self._checkpoint_state = candidate.as_state(checkpoint_key=CHECKPOINT_KEY)
                    for row in pending:
                        yield StreamRecord(data=row, file_info=None)
                    durable.persist(candidate)
                    pending = []
                if cancelled:
                    from backend.core.connectors.runtime import SyncCancelledError

                    raise SyncCancelledError(processed_so_far=emitted)

        if duplicate_rows:
            # Loud, because the rows themselves look perfectly healthy: status
            # ok, a real body, the requested URL echoed back. The only evidence
            # is that the bodies are identical to each other.
            logger.warning(
                "web_pages: %d of %d fetched page(s) returned a body identical to "
                "another URL in this run (%.0f%%). The site is very likely ignoring "
                "part of the URL -- a path segment or query parameter it does not "
                "recognise -- and serving a default page instead of 404ing. Check "
                "the URL format against the site's own navigation before treating "
                "these as distinct pages; see the duplicate_of_url column.",
                duplicate_rows,
                emitted,
                100.0 * duplicate_rows / max(emitted, 1),
            )
