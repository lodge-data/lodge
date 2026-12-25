"""Bluesky author-feed stream implementation."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, AsyncIterator, ClassVar, Optional

import httpx

from backend.core.connectors.sources.base import StateMode, Stream, StreamRecord, SyncMode
from backend.core.connectors.sources.bluesky.records import _row_from_feed_item

if TYPE_CHECKING:
    from backend.core.connectors.sources.bluesky.source import BlueskySource


class BlueskyAuthorFeedStream(Stream):
    """One stream per configured handle."""

    state_mode: ClassVar[StateMode] = "internal"
    cursor_field: ClassVar[Optional[str]] = "indexed_at"
    emit_documents: ClassVar[bool] = False

    def __init__(self, *, source: BlueskySource, handle: str) -> None:
        self._source = source
        self._handle = handle
        self.name = handle  # type: ignore[misc]
        self.primary_key = ["handle", "post_uri"]  # type: ignore[misc]

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[StreamRecord]:
        del sync_mode
        prior_cursor: Optional[str] = (stream_state or {}).get("latest_indexed_at")
        is_first_sync = prior_cursor is None
        initial_floor = (
            datetime.now(timezone.utc) - timedelta(days=self._source._initial_lookback_days)
        ).isoformat()

        latest_seen = prior_cursor
        emitted = 0
        page_cursor: Optional[str] = None

        async with httpx.AsyncClient(
            timeout=self._source._timeout_seconds,
            headers={"User-Agent": self._source._user_agent},
        ) as client:
            while emitted < self._source._max_posts_per_handle:
                body = await self._source._fetch_feed_page(client, self._handle, page_cursor)
                if body is None:
                    return
                feed = body.get("feed")
                if not isinstance(feed, list) or not feed:
                    break

                synced_at = datetime.now(timezone.utc).isoformat()
                exhausted = False
                for item in feed:
                    if emitted >= self._source._max_posts_per_handle:
                        break
                    if not isinstance(item, dict):
                        continue
                    row = _row_from_feed_item(handle=self._handle, item=item, synced_at=synced_at)
                    if row is None:
                        continue
                    indexed_at = row.get("indexed_at")

                    if (
                        prior_cursor is not None
                        and isinstance(indexed_at, str)
                        and indexed_at <= prior_cursor
                    ):
                        exhausted = True
                        break
                    if is_first_sync and isinstance(indexed_at, str) and indexed_at < initial_floor:
                        exhausted = True
                        break

                    self._source._accumulator.append(row)
                    emitted += 1

                    if isinstance(indexed_at, str) and (
                        latest_seen is None or indexed_at > latest_seen
                    ):
                        latest_seen = indexed_at
                        self._source._pending_state[self._handle] = {
                            "latest_indexed_at": latest_seen
                        }
                    yield StreamRecord(data=row, file_info=None)

                if exhausted:
                    break
                next_cursor = body.get("cursor")
                if not isinstance(next_cursor, str) or not next_cursor:
                    break
                page_cursor = next_cursor

        if is_first_sync and self._handle not in self._source._pending_state:
            self._source._pending_state[self._handle] = {"latest_indexed_at": initial_floor}

    def get_updated_state(
        self,
        current_stream_state: Optional[dict[str, Any]],
        latest_record_data: dict[str, Any],
    ) -> dict[str, Any]:
        del latest_record_data
        pending = self._source._pending_state.get(self._handle)
        if pending is None:
            return current_stream_state or {}
        return pending
