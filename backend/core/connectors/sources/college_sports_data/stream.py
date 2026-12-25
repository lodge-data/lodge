"""Stream implementation for college sports data connectors."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, AsyncIterator, ClassVar, Optional

import httpx

from backend.core.connectors.sources.base import StateMode, Stream, StreamRecord, SyncMode
from backend.core.connectors.sources.college_sports_data.contracts import (
    CollegeSportsStreamSpec,
)
from backend.core.connectors.sources.college_sports_data.records import (
    _flatten_record,
    _record_id,
)

if TYPE_CHECKING:
    from backend.core.connectors.sources.college_sports_data.source import _CollegeSportsDataSource

logger = logging.getLogger(__name__)


class CollegeSportsDataStream(Stream):
    """One OpenAPI endpoint stream materialized as one DataTable snapshot."""

    state_mode: ClassVar[StateMode] = "internal"

    def __init__(self, *, source: _CollegeSportsDataSource, spec: CollegeSportsStreamSpec) -> None:
        self._source = source
        self._spec = spec
        self.name = spec.table_name  # type: ignore[misc]
        self.primary_key = "_lodge_record_id"  # type: ignore[misc]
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

        seen_record_ids: set[str] = set()
        count = 0
        async with httpx.AsyncClient(
            timeout=45.0,
            headers=self._source._headers(),
        ) as client:
            request_params = await self._source._request_params_for(self._spec, client)
            for params in request_params:
                for record in await self._source._fetch_records(client, self._spec.path, params):
                    record_id = _record_id(self.name, record)
                    if record_id in seen_record_ids:
                        continue
                    seen_record_ids.add(record_id)
                    row = {
                        "_lodge_record_id": record_id,
                        "_lodge_stream": self.name,
                    }
                    row.update(_flatten_record(record))
                    if materialize:
                        self._source._accumulator[self.name].append(row)
                    yield StreamRecord(data=row, file_info=None)
                    count += 1
                    if count >= self._source._max_records:
                        logger.warning(
                            "%s stream %s truncated at max_records_per_stream=%d",
                            self._source.connector_type,
                            self.name,
                            self._source._max_records,
                        )
                        return
