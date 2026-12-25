"""Stream implementation for openFDA connector runs."""

# mypy: ignore-errors

from __future__ import annotations

from typing import TYPE_CHECKING, Any, AsyncIterator, ClassVar, Optional

import httpx

from backend.core.connectors.sources.base import StateMode, Stream, StreamRecord, SyncMode
from backend.core.connectors.sources.openfda.config import (
    _COUNT_FIELDS,
    _DRUGSFDA_ENDPOINT,
    _EVENT_ENDPOINT,
    _LABEL_ENDPOINT,
    _UNAUTHENTICATED_COUNT_LIMIT,
    _label_search_for_drug,
    _query_source_url,
    _search_for_drug,
)
from backend.core.connectors.sources.openfda.records import (
    _flatten_drugsfda,
    _flatten_event_sample,
    _flatten_label,
    _now_iso,
    _rows_from_count_response,
)

if TYPE_CHECKING:
    from backend.core.connectors.sources.openfda.source import OpenFDASource


class OpenFDADrugStream(Stream):
    """One bounded full-refresh stream per configured drug substance."""

    state_mode: ClassVar[StateMode] = "internal"
    cursor_field: ClassVar[Optional[str]] = "fetched_at"
    emit_documents: ClassVar[bool] = False

    def __init__(self, *, source: OpenFDASource, drug: str) -> None:
        self._source = source
        self._drug = drug
        self.name = f"openfda_{drug.replace(' ', '_')}"  # type: ignore[misc]
        self.primary_key = ["drug_query", "source_url"]  # type: ignore[misc]

    async def read_records(
        self,
        sync_mode: SyncMode,
        stream_state: Optional[dict[str, Any]] = None,
    ) -> AsyncIterator[StreamRecord]:
        del sync_mode, stream_state
        fetched_at = _now_iso()
        search_query = _search_for_drug(self._drug)
        label_search_query = _label_search_for_drug(self._drug)
        async with httpx.AsyncClient(
            timeout=self._source._timeout_seconds,
            headers={"User-Agent": self._source._user_agent},
        ) as client:
            for field_key in self._source._count_fields:
                field_info = _COUNT_FIELDS[field_key]
                count_limit = self._source._count_limit
                if not self._source._api_key:
                    count_limit = min(count_limit, _UNAUTHENTICATED_COUNT_LIMIT)
                params = {
                    "search": search_query,
                    "count": field_info["field"],
                    "limit": count_limit,
                }
                payload = await self._source._get_json(
                    client,
                    _EVENT_ENDPOINT,
                    params,
                    drug=self._drug,
                    purpose=f"count:{field_key}",
                )
                source_url = _query_source_url(
                    _EVENT_ENDPOINT,
                    params,
                )
                if payload is not None:
                    rows = _rows_from_count_response(
                        drug=self._drug,
                        field_key=field_key,
                        field=field_info["field"],
                        label=field_info["label"],
                        ontology_hint=field_info["ontology_hint"],
                        query=search_query,
                        payload=payload,
                        fetched_at=fetched_at,
                        source_url=source_url,
                    )
                    self._source._count_rows.extend(rows)
                    for row in rows:
                        yield StreamRecord(data={**row, "_openfda_table": "count_facts"})
                await self._source._delay_between_requests()

            if self._source._event_sample_limit > 0:
                params = {
                    "search": search_query,
                    "sort": "receivedate:desc",
                    "limit": self._source._event_sample_limit,
                }
                payload = await self._source._get_json(
                    client,
                    _EVENT_ENDPOINT,
                    params,
                    drug=self._drug,
                    purpose="event_samples",
                )
                source_url = _query_source_url(
                    _EVENT_ENDPOINT,
                    params,
                )
                if payload is not None and isinstance(payload.get("results"), list):
                    for event in payload["results"]:
                        if not isinstance(event, dict):
                            continue
                        row = _flatten_event_sample(
                            drug=self._drug,
                            query=search_query,
                            event=event,
                            fetched_at=fetched_at,
                            source_url=source_url,
                        )
                        if row is None:
                            continue
                        self._source._event_rows.append(row)
                        yield StreamRecord(data={**row, "_openfda_table": "event_samples"})
                await self._source._delay_between_requests()

            if self._source._label_limit > 0:
                params = {
                    "search": label_search_query,
                    "sort": "effective_time:desc",
                    "limit": self._source._label_limit,
                }
                payload = await self._source._get_json(
                    client,
                    _LABEL_ENDPOINT,
                    params,
                    drug=self._drug,
                    purpose="labels",
                )
                source_url = _query_source_url(
                    _LABEL_ENDPOINT,
                    params,
                )
                if payload is not None and isinstance(payload.get("results"), list):
                    for label in payload["results"]:
                        if not isinstance(label, dict):
                            continue
                        row = _flatten_label(
                            drug=self._drug,
                            query=label_search_query,
                            label=label,
                            fetched_at=fetched_at,
                            source_url=source_url,
                        )
                        if row is None:
                            continue
                        self._source._label_rows.append(row)
                        yield StreamRecord(data={**row, "_openfda_table": "label_snapshots"})
                await self._source._delay_between_requests()

            if self._source._drugsfda_limit > 0:
                params = {
                    "search": label_search_query,
                    "limit": self._source._drugsfda_limit,
                }
                payload = await self._source._get_json(
                    client,
                    _DRUGSFDA_ENDPOINT,
                    params,
                    drug=self._drug,
                    purpose="drugsfda",
                )
                source_url = _query_source_url(
                    _DRUGSFDA_ENDPOINT,
                    params,
                )
                if payload is not None and isinstance(payload.get("results"), list):
                    for record in payload["results"]:
                        if not isinstance(record, dict):
                            continue
                        rows = _flatten_drugsfda(
                            drug=self._drug,
                            query=label_search_query,
                            record=record,
                            fetched_at=fetched_at,
                            source_url=source_url,
                        )
                        self._source._drugsfda_rows.extend(rows)
                        for row in rows:
                            yield StreamRecord(
                                data={**row, "_openfda_table": "drugsfda_submissions"}
                            )

        if self._drug not in self._source._matched_drugs:
            self._source.skip_drug_without_matches(self._drug)
            return
        self._source._pending_state[self._drug] = {
            "last_full_refresh_at": fetched_at,
            "count_fields": list(self._source._count_fields),
        }

    def get_updated_state(
        self,
        current_stream_state: Optional[dict[str, Any]],
        latest_record_data: dict[str, Any],
    ) -> dict[str, Any]:
        del latest_record_data
        pending = self._source._pending_state.get(self._drug)
        if pending is None:
            return current_stream_state or {}
        return pending
