"""FRED series stream implementation."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, AsyncIterator, ClassVar, Optional

import httpx

from backend.core.connectors.sources.base import StateMode, Stream, StreamRecord, SyncMode
from backend.core.connectors.sources.fred.records import _row_from_observation

if TYPE_CHECKING:
    from backend.core.connectors.sources.fred.source import FREDSource


class FREDSeriesStream(Stream):
    """One stream per configured FRED series."""

    state_mode: ClassVar[StateMode] = "internal"
    cursor_field: ClassVar[Optional[str]] = "date"
    emit_documents: ClassVar[bool] = False

    def __init__(self, *, source: FREDSource, series_id: str) -> None:
        self._source = source
        self._series_id = series_id
        self.name = series_id  # type: ignore[misc]
        self.primary_key = ["series_id", "date"]  # type: ignore[misc]

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[StreamRecord]:
        del sync_mode
        prior_cursor: Optional[str] = (stream_state or {}).get("last_date")
        observation_start = prior_cursor or self._source._observation_start

        async with httpx.AsyncClient(
            timeout=self._source._timeout_seconds,
            headers={"User-Agent": self._source._user_agent},
        ) as client:
            metadata = await self._source._fetch_series_metadata(client, self._series_id)
            if metadata is None:
                return
            observations = await self._source._fetch_observations(
                client, self._series_id, observation_start
            )
            if not observations:
                return

            synced_at = datetime.now(timezone.utc).isoformat()
            latest_seen: Optional[str] = prior_cursor

            for obs in observations:
                date = obs.get("date")
                if not isinstance(date, str):
                    continue
                if prior_cursor is not None and date <= prior_cursor:
                    continue
                row = _row_from_observation(
                    series_id=self._series_id,
                    observation=obs,
                    metadata=metadata,
                    synced_at=synced_at,
                )
                self._source._accumulator.append(row)
                if latest_seen is None or date > latest_seen:
                    latest_seen = date
                    self._source._pending_state[self._series_id] = {"last_date": date}
                yield StreamRecord(data=row, file_info=None)

    def get_updated_state(
        self,
        current_stream_state: Optional[dict[str, Any]],
        latest_record_data: dict[str, Any],
    ) -> dict[str, Any]:
        del latest_record_data
        pending = self._source._pending_state.get(self._series_id)
        if pending is None:
            return current_stream_state or {}
        return pending
