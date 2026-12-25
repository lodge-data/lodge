"""Hacker News ranking stream implementation."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, AsyncIterator, ClassVar, Optional

import httpx

from backend.core.connectors.sources.base import StateMode, Stream, StreamRecord, SyncMode
from backend.core.connectors.sources.hackernews.config import _ITEM_FETCH_CONCURRENCY
from backend.core.connectors.sources.hackernews.records import _row_from_item

if TYPE_CHECKING:
    from backend.core.connectors.sources.hackernews.source import HackerNewsSource


class HackerNewsRankingStream(Stream):
    """One stream per configured ranking list."""

    state_mode: ClassVar[StateMode] = "internal"
    cursor_field: ClassVar[Optional[str]] = None
    emit_documents: ClassVar[bool] = False

    def __init__(self, *, source: HackerNewsSource, stream_name: str) -> None:
        self._source = source
        self._stream_name = stream_name
        self.name = stream_name  # type: ignore[misc]
        self.primary_key = ["stream", "item_id"]  # type: ignore[misc]

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[StreamRecord]:
        del sync_mode, stream_state
        async with httpx.AsyncClient(
            timeout=self._source._timeout_seconds,
            headers={"User-Agent": self._source._user_agent},
            follow_redirects=True,
        ) as client:
            ids = await self._source._fetch_ranking_ids(client, self._stream_name)
            if not ids:
                return

            ids = ids[: self._source._max_items_per_stream]
            synced_at = datetime.now(timezone.utc).isoformat()
            semaphore = asyncio.Semaphore(_ITEM_FETCH_CONCURRENCY)

            async def _fetch_with_limit(item_id: int) -> Optional[dict[str, Any]]:
                async with semaphore:
                    return await self._source._fetch_item(client, item_id)

            items = await asyncio.gather(*(_fetch_with_limit(i) for i in ids))

            for rank, (item_id, item) in enumerate(zip(ids, items), start=1):
                if item is None:
                    continue
                row = _row_from_item(
                    stream=self._stream_name,
                    item_id=item_id,
                    rank=rank,
                    item=item,
                    synced_at=synced_at,
                )
                self._source._accumulator.append(row)
                yield StreamRecord(data=row, file_info=None)
