"""GDELT query stream implementation."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, AsyncIterator, ClassVar, Optional

import httpx

from backend.core.connectors.sources.base import StateMode, Stream, StreamRecord, SyncMode
from backend.core.connectors.sources.gdelt.records import _row_from_article

if TYPE_CHECKING:
    from backend.core.connectors.sources.gdelt.source import GDELTSource


class GDELTQueryStream(Stream):
    """One stream per configured GDELT query."""

    state_mode: ClassVar[StateMode] = "internal"
    cursor_field: ClassVar[Optional[str]] = "seendate_iso"
    emit_documents: ClassVar[bool] = False

    def __init__(self, *, source: GDELTSource, query: str) -> None:
        self._source = source
        self._query = query
        self.name = (query[:60] + "...") if len(query) > 60 else query  # type: ignore[misc]
        self.primary_key = ["query", "url"]  # type: ignore[misc]

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[StreamRecord]:
        del sync_mode
        prior_cursor: Optional[str] = (stream_state or {}).get("latest_seendate")

        async with httpx.AsyncClient(
            timeout=self._source._timeout_seconds,
            headers={"User-Agent": self._source._user_agent},
        ) as client:
            articles = await self._source._fetch_articles(client, self._query)
            if not articles:
                return

            synced_at = datetime.now(timezone.utc).isoformat()
            latest_seen = prior_cursor

            for article in articles:
                row = _row_from_article(query=self._query, article=article, synced_at=synced_at)
                if row is None:
                    continue
                seendate_iso = row.get("seendate_iso")
                if (
                    prior_cursor is not None
                    and isinstance(seendate_iso, str)
                    and seendate_iso <= prior_cursor
                ):
                    continue
                self._source._accumulator.append(row)
                if isinstance(seendate_iso, str) and (
                    latest_seen is None or seendate_iso > latest_seen
                ):
                    latest_seen = seendate_iso
                    self._source._pending_state[self._query] = {"latest_seendate": latest_seen}
                yield StreamRecord(data=row, file_info=None)

    def get_updated_state(
        self,
        current_stream_state: Optional[dict[str, Any]],
        latest_record_data: dict[str, Any],
    ) -> dict[str, Any]:
        del latest_record_data
        pending = self._source._pending_state.get(self._query)
        if pending is None:
            return current_stream_state or {}
        return pending
