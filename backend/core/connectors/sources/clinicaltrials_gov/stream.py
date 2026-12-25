"""Stream implementation for ClinicalTrials.gov study search results."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, AsyncIterator, ClassVar, Optional

import httpx

from backend.core.connectors.sources.base import StateMode, Stream, StreamRecord, SyncMode
from backend.core.connectors.sources.clinicaltrials_gov.records import _study_to_rows

if TYPE_CHECKING:
    from backend.core.connectors.sources.clinicaltrials_gov.source import (
        ClinicalTrialsGovSource,
    )


class ClinicalTrialsGovStudiesStream(Stream):
    state_mode: ClassVar[StateMode] = "internal"
    cursor_field: ClassVar[Optional[str]] = None
    emit_documents: ClassVar[bool] = False
    name: ClassVar[str] = "clinicaltrials_gov_studies"
    primary_key: ClassVar[str] = "nct_id"

    def __init__(self, *, source: ClinicalTrialsGovSource) -> None:
        self._source = source

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[StreamRecord]:
        del sync_mode, stream_state
        emitted = 0
        page_token: str | None = None
        synced_at = datetime.now(timezone.utc).isoformat()
        async with httpx.AsyncClient(
            timeout=self._source._timeout_seconds,
            headers={"User-Agent": self._source._user_agent},
        ) as client:
            while emitted < self._source._max_studies:
                page_size = min(self._source._page_size, self._source._max_studies - emitted)
                body = await self._source._fetch_page(
                    client,
                    page_token=page_token,
                    page_size=page_size,
                )
                if body is None:
                    return
                studies = body.get("studies")
                if not isinstance(studies, list) or not studies:
                    return
                for study in studies:
                    if not isinstance(study, dict):
                        continue
                    rows = _study_to_rows(
                        query_term=self._source._query_term,
                        study=study,
                        synced_at=synced_at,
                    )
                    if rows is None or not rows["studies"]:
                        continue
                    study_row = rows["studies"][0]
                    nct_id = study_row["nct_id"]
                    if nct_id in self._source._seen_nct_ids:
                        continue
                    self._source._seen_nct_ids.add(nct_id)
                    for key, table_rows in rows.items():
                        self._source._accumulators[key].extend(table_rows)
                    emitted += 1
                    yield StreamRecord(data=study_row, file_info=None)
                    if emitted >= self._source._max_studies:
                        return
                next_token = body.get("nextPageToken")
                page_token = next_token if isinstance(next_token, str) and next_token else None
                if page_token is None:
                    return
