"""Stream implementation for USGS earthquake summary feeds."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, AsyncIterator, ClassVar, Optional

import httpx

from backend.core.connectors.sources.base import StateMode, Stream, StreamRecord, SyncMode
from backend.core.connectors.sources.http_retry import async_httpx_request_with_retries
from backend.core.connectors.sources.usgs_earthquakes.config import _USER_AGENT, _USGS_BASE
from backend.core.connectors.sources.usgs_earthquakes.records import iter_earthquake_rows

if TYPE_CHECKING:
    from backend.core.connectors.sources.usgs_earthquakes.source import UsgsEarthquakesSource


class UsgsEarthquakesStream(Stream):
    """One stream per configured feed window."""

    state_mode: ClassVar[StateMode] = "internal"

    def __init__(self, *, source: UsgsEarthquakesSource, feed: str) -> None:
        self._source = source
        self._feed = feed
        self.name = f"earthquakes_{feed}"  # type: ignore[misc]
        self.primary_key = "id"  # type: ignore[misc]
        self.emit_documents = not source._materialize_tables  # type: ignore[misc]

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[StreamRecord]:
        del sync_mode, stream_state

        materialize = self._source._materialize_tables
        if materialize:
            self._source._accumulator.setdefault(self.name, [])
            self._source._stream_meta[self.name] = {
                "primary_key": "id",
                "feed": self._feed,
            }

        url = f"{_USGS_BASE}/{self._feed}.csv"
        async with httpx.AsyncClient(timeout=30.0, headers={"User-Agent": _USER_AGENT}) as client:
            resp = await async_httpx_request_with_retries(client, "GET", url)
            resp.raise_for_status()
            text = resp.text

        rows = iter_earthquake_rows(text, include_geometry=self._source._include_geometry)
        for row in rows:
            if materialize:
                self._source._accumulator[self.name].append(row)
            yield StreamRecord(data=row, file_info=None)
