"""Time-series reads mixed into :class:`OntologyReads`.

The mixin keeps the public ``client.ontology(project_id)`` surface intact
while keeping the bounded ontology namespace focused on entity and
relationship reads.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal, Optional, Sequence
from urllib.parse import quote

from lodge_sdk.ontology_summary_validation import normalize_history_summary
from lodge_sdk.ontology_summary_wire import summary_decoder
from lodge_sdk.ontology_validation import (
    _GRANULARITIES,
    OntologyRequestError,
    _integer,
    _iso,
    _strings,
    _text,
    _uuid,
    _uuid_list,
)
from lodge_sdk.summary_retry import SummaryRetryPolicy, retry_summary_read

if TYPE_CHECKING:
    from lodge_sdk.client import LodgeClient

Granularity = Literal["raw", "minute", "hour", "day", "month", "year"]


class OntologyTimeSeriesReadsMixin:
    """Time-series methods for :class:`lodge_sdk.ontology.OntologyReads`."""

    if TYPE_CHECKING:
        _client: LodgeClient
        _summary_retry: SummaryRetryPolicy

        def _params(self, **query: Any) -> dict[str, Any]: ...

        def _entity_path(self, entity_id: str, suffix: str = "") -> str: ...

    def list_entity_time_series(self, entity_id: str) -> list[Any]:
        return list(
            self._client.get(self._entity_path(entity_id, "/timeseries"), params=self._params())
            or []
        )

    def get_entity_time_series(
        self,
        entity_id: str,
        property_name: str,
        *,
        start: Any,
        end: Any,
        granularity: Granularity = "raw",
        limit: Optional[int] = None,
    ) -> Any:
        name = _text(property_name, "property_name")
        if not name:
            raise OntologyRequestError("property_name is required.")
        if granularity not in _GRANULARITIES:
            raise OntologyRequestError(
                "granularity must be raw, minute, hour, day, month, or year."
            )
        return self._client.get(
            self._entity_path(entity_id, f"/timeseries/{quote(name, safe='')}"),
            params=self._params(
                start=_iso(start, "start"),
                end=_iso(end, "end"),
                granularity=granularity,
                limit=_integer(limit, "limit", 10_000, 1),
            ),
        )

    def get_entity_time_series_snapshot(self, entity_id: str, *, as_of: Any) -> Any:
        return self._client.get(
            f"/api/network/entity/{_uuid(entity_id, 'entity_id')}/timeseries-snapshot",
            params=self._params(as_of=_iso(as_of, "as_of")),
        )

    def _post_snapshot_batch(self, body: dict[str, Any], *, retry: bool) -> Any:
        def read() -> Any:
            return self._client.post(
                "/api/ontology/entities/timeseries-snapshot/batch",
                params=self._params(),
                json_body=body,
                # The summary policy below waits these out under its own budget.
                retry=not retry,
                read=True,
            )

        return retry_summary_read(read, self._summary_retry) if retry else read()

    def get_entities_time_series_snapshot(
        self,
        entity_ids: Sequence[str],
        *,
        as_of: Any,
        property_names: Optional[Sequence[str]] = None,
        include_snapshot: bool = True,
        include_history: bool = False,
        history_summary: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        if not isinstance(include_snapshot, bool):
            raise OntologyRequestError("include_snapshot must be a boolean.")
        if not isinstance(include_history, bool):
            raise OntologyRequestError("include_history must be a boolean.")
        summary = None
        if history_summary is not None:
            summary = normalize_history_summary(history_summary)
        if not include_snapshot and summary is None:
            raise OntologyRequestError("include_snapshot=False requires history_summary.")
        body = {
            "entity_ids": _uuid_list(entity_ids, "entity_ids"),
            "as_of": _iso(as_of, "as_of"),
            "property_names": (
                None if property_names is None else _strings(property_names, "property_names")
            ),
            **({"include_snapshot": False} if not include_snapshot else {}),
            **({"include_history": True} if include_history else {}),
            **({"history_summary": summary} if summary is not None else {}),
        }
        result = self._post_snapshot_batch(body, retry=summary is not None)
        decode = summary_decoder(result)
        return {
            "as_of": result.get("as_of"),
            **(
                {"histories_complete": result.get("histories_complete") is True}
                if include_history
                else {}
            ),
            **(
                {"summaries_complete": result.get("summaries_complete") is True}
                if summary is not None
                else {}
            ),
            "items": [
                {
                    "entity_id": item.get("entity_id"),
                    "values": list(item.get("values") or []),
                    **({"histories": item.get("histories") or {}} if include_history else {}),
                    **(
                        {"summaries": decode(item.get("summaries") or [])}
                        if summary is not None
                        else {}
                    ),
                }
                for item in result.get("items") or []
            ],
            **({"summary_index": result.get("summary_index")} if "summary_index" in result else {}),
        }

    def query_entities_time_series_summary(
        self,
        *,
        entity_type: str,
        property_names: Sequence[str],
        history_summary: dict[str, Any],
        prop: Optional[Sequence[str]] = None,
        group_filters: Optional[dict[str, Sequence[str]]] = None,
        fields: Optional[Sequence[str]] = None,
        limit: Optional[int] = None,
        cursor: Optional[str] = None,
    ) -> dict[str, Any]:
        name = _text(entity_type, "entity_type")
        if not name:
            raise OntologyRequestError("entity_type is required.")
        filters = group_filters or {}
        if not isinstance(filters, dict):
            raise OntologyRequestError("group_filters must be an object.")
        normalized_filters = {
            str(key): _strings(values, f"group_filters.{key}") for key, values in filters.items()
        }
        summary = normalize_history_summary(history_summary)
        result = self._post_snapshot_batch(
            {
                "entity_ids": [],
                "cohort": {
                    "entity_type": name,
                    "prop": _strings(prop, "prop"),
                    "group_filters": normalized_filters,
                    "fields": _strings(fields, "fields"),
                    "limit": _integer(limit, "limit", 1_000, 1),
                    "cursor": _uuid(cursor, "cursor") if cursor is not None else None,
                },
                "as_of": summary["end"],
                "include_snapshot": False,
                "property_names": _strings(property_names, "property_names"),
                "history_summary": summary,
            },
            retry=True,
        )
        decode = summary_decoder(result)
        return {
            "as_of": result.get("as_of"),
            "summaries_complete": result.get("summaries_complete") is True,
            "has_more": result.get("has_more") is True,
            "next_cursor": result.get("next_cursor"),
            "requested_limit": result.get("requested_limit"),
            "effective_limit": result.get("effective_limit"),
            **{
                key: result[key]
                for key in ("summary_index", "summary_transitions", "summary_projection")
                if key in result
            },
            "items": [
                {**item, "summaries": decode(item.get("summaries") or [])}
                for item in result.get("items") or []
            ],
        }


__all__ = ["Granularity", "OntologyTimeSeriesReadsMixin"]
