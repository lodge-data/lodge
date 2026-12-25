"""Paginated HTTP dataset stream loop with durable page boundaries."""

from __future__ import annotations

from collections.abc import AsyncIterator
from itertools import chain
from typing import TYPE_CHECKING, Any, Callable, Optional, Protocol, cast

import httpx

from backend.core.connectors.sources.base import StreamRecord
from backend.core.connectors.sources.http_dataset.records import HttpDatasetDataError

if TYPE_CHECKING:
    from backend.core.connectors.sources.http_dataset.source import HttpDatasetSource


class BoundHttpDatasetStream(Protocol):
    _source: HttpDatasetSource
    _should_cancel: Callable[[], bool] | None
    _checkpoint_state: dict[str, Any]

    async def _download_one(
        self,
        client: httpx.AsyncClient,
        request_plan: Any,
        *,
        byte_budget: int,
        url: str | None = None,
    ) -> tuple[bytes, str, int]: ...


async def read_durable_records(
    stream: BoundHttpDatasetStream,
    stream_state: Optional[dict[str, Any]],
) -> AsyncIterator[StreamRecord]:
    """Commit one response page before advancing its durable cursor."""

    from backend.core.connectors.sources.http_dataset.paging import (
        build_request,
        has_more,
        next_cursor,
        page_cap_exceeded_message,
    )
    from backend.core.connectors.sources.http_dataset.source import (
        FetchedPage,
        _combination_label,
        _page_filename,
    )

    source = stream._source
    durable = source._durable_pages
    if durable is None:
        raise RuntimeError("Durable HTTP dataset runtime is not bound")
    checkpoint = durable.prepare(stream_state)
    stream._checkpoint_state = durable.persisted_state()
    targets = source._targets
    pagination = source._plan.pagination
    max_pages = pagination.max_pages if pagination is not None else 1

    from lodge_egress import AsyncGuardedTransport

    async with httpx.AsyncClient(
        timeout=source._timeout,
        transport=AsyncGuardedTransport(),
        follow_redirects=False,
        trust_env=False,
    ) as client:
        while not checkpoint.complete:
            combination_index = checkpoint.next_combination_index
            page_index = checkpoint.next_page_index
            target = targets[combination_index]
            label_text = _combination_label(source._plan, target)
            if page_index >= max_pages:
                if pagination is None:
                    raise RuntimeError("Unpaged HTTP dataset advanced beyond its only request")
                raise HttpDatasetDataError(
                    page_cap_exceeded_message(
                        pagination,
                        combination_label=label_text,
                    )
                )
            if stream._should_cancel and stream._should_cancel():
                return

            request = build_request(
                source._plan,
                base_body=source._body_for(target.day),
                combination=target.combination,
                page_index=page_index,
                cursor=checkpoint.next_cursor,
            )
            try:
                body, content_type, consumed = await stream._download_one(
                    client,
                    request,
                    byte_budget=source._max_download_bytes,
                    url=source._url_for(target.day),
                )
            except httpx.HTTPStatusError as exc:
                if not source._skips_missing(exc, page_index):
                    raise
                # The date's file is not published: record it and move on,
                # through the same durable boundary as a fetched page.
                checkpoint = durable.commit_page(
                    iter(()),
                    downloaded_bytes=checkpoint.downloaded_bytes,
                    next_combination_index=combination_index + 1,
                    next_page_index=0,
                    next_cursor=None,
                    complete=combination_index + 1 == len(targets),
                    skipped=(*checkpoint.skipped, str(target.day)),
                )
                stream._checkpoint_state = durable.persisted_state()
                continue
            if stream._should_cancel and stream._should_cancel():
                return
            source._content_type = content_type
            page = FetchedPage(
                body=body,
                content_type=content_type,
                page_index=page_index,
                labels=source._target_labels(target),
                filename=_page_filename(source._snapshot_filename, label_text, page_index),
            )

            rows = source._rows_in_page(page)
            marker = object()
            first = next(rows, marker)
            # A page whose rows were all removed by row_filter still counts
            # as a non-empty page: only an empty source page ends the walk.
            has_rows = first is not marker or source._page_has_filtered_rows(page)
            payload = source._payload_envelope(body)
            more = has_more(pagination, payload) if pagination is not None else False
            following_cursor = next_cursor(pagination, payload) if pagination is not None else None
            combination_complete = (
                pagination is None
                or more is False
                or not has_rows
                or (pagination.mode == "cursor" and following_cursor is None)
            )
            next_combination_index = (
                combination_index + 1 if combination_complete else combination_index
            )
            complete = next_combination_index == len(targets)
            rows_for_commit = (
                iter(()) if first is marker else chain((cast(dict[str, Any], first),), rows)
            )
            checkpoint = durable.commit_page(
                rows_for_commit,
                downloaded_bytes=checkpoint.downloaded_bytes + consumed,
                next_combination_index=next_combination_index,
                next_page_index=0 if combination_complete else page_index + 1,
                next_cursor=None if combination_complete else following_cursor,
                complete=complete,
            )
            # Only ever expose the last FLUSHED cursor: commit_page's return
            # value is optimistic while pages sit in the buffer, and this
            # state can be re-persisted at stream end via
            # pending_stream_states, which must never outrun the commits.
            stream._checkpoint_state = durable.persisted_state()

            if has_rows:
                for row in source._rows_in_page(page):
                    source._processed_rows += 1
                    yield StreamRecord(data=row)


__all__ = ["read_durable_records"]
