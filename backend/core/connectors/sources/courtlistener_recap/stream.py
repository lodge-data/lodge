"""Stream implementation for CourtListener RECAP resources."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any, ClassVar, Optional

from backend.core.connectors.sources.base import StateMode, Stream, StreamRecord, SyncMode
from backend.core.connectors.sources.courtlistener_recap.config import (
    _api_url_for_resource,
    _params,
    _validate_next_url,
)
from backend.core.connectors.sources.courtlistener_recap.records import (
    _has_plain_text,
    _parse_datetime,
    _results,
    _row_to_record,
)

if TYPE_CHECKING:
    from backend.core.connectors.sources.courtlistener_recap.source import (
        CourtListenerRECAPSource,
    )


class CourtListenerRECAPStream(Stream):
    name: ClassVar[str] = "courtlistener_recap"
    primary_key: ClassVar[str] = "lodge_record_id"
    cursor_field: ClassVar[Optional[str]] = "date_modified"
    state_mode: ClassVar[StateMode] = "internal"

    def __init__(self, source: CourtListenerRECAPSource) -> None:
        self._source = source

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[StreamRecord]:
        state_cursor = _parse_datetime((stream_state or {}).get("date_modified"))
        yielded = 0
        next_url: Optional[str] = _api_url_for_resource(self._source.resource)
        params: Optional[dict[str, Any]] = _params(self._source.normalized_config)
        if sync_mode == SyncMode.INCREMENTAL and state_cursor is not None and params is not None:
            params.setdefault("date_modified__gt", state_cursor.isoformat())
        while next_url:
            payload = await asyncio.to_thread(
                self._source.fetch_page_sync,
                next_url,
                params,
            )
            params = None
            for row in _results(payload):
                if (
                    self._source.resource == "recap_documents"
                    and self._source.require_plain_text
                    and not _has_plain_text(row)
                ):
                    continue
                modified_at = _parse_datetime(row.get("date_modified"))
                if (
                    sync_mode == SyncMode.INCREMENTAL
                    and state_cursor is not None
                    and modified_at is not None
                    and modified_at <= state_cursor
                ):
                    continue
                yield StreamRecord(
                    data=_row_to_record(
                        self._source.resource,
                        row,
                        self._source.normalized_config,
                    )
                )
                yielded += 1
                if yielded >= self._source.max_records_per_sync:
                    return
            next_url = _validate_next_url(payload.get("next"))

    def get_updated_state(
        self,
        current_stream_state: Optional[dict[str, Any]],
        latest_record_data: dict[str, Any],
    ) -> dict[str, Any]:
        current = dict(current_stream_state or {})
        next_value = latest_record_data.get("date_modified")
        if next_value is None:
            return current
        current_value = current.get("date_modified")
        if current_value is None or str(next_value) > str(current_value):
            current["date_modified"] = str(next_value)
        return current
