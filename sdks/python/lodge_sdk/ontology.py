"""Ontology reads, the Python twin of the TypeScript ``ontology`` module: same
methods, options, routes and result shapes (snake_case here), returning the
API's parsed JSON as plain dicts and lists.

Paths carry the ``/api`` prefix the deployment serves, matching
:meth:`LodgeClient.request`'s contract that ``base_url`` is the host root.
"""

from __future__ import annotations

import uuid
from typing import Any, Literal, Optional, Sequence

from lodge_sdk.client import LodgeClient
from lodge_sdk.ontology_computed_values import OntologyComputedValueReadsMixin
from lodge_sdk.ontology_identifiers import OntologyIdentifierReadsMixin
from lodge_sdk.ontology_timeseries import Granularity, OntologyTimeSeriesReadsMixin
from lodge_sdk.ontology_traversal import OntologyTraversalReadsMixin
from lodge_sdk.ontology_validation import (
    OntologyRequestError,
    _integer,
    _optional_iso,
    _page,
    _strings,
    _text,
    _uuid,
    _uuid_list,
    _view,
)
from lodge_sdk.summary_retry import SummaryRetryPolicy

EntityView = Literal["full", "summary"]


#: Lodge returns at most this many records a page with every property on them.
MAX_FULL_PAGE = 200
#: The largest page Lodge accepts; a larger limit is refused, never cut short.
MAX_PAGE = 10_000


class OntologyReads(
    OntologyTimeSeriesReadsMixin,
    OntologyTraversalReadsMixin,
    OntologyComputedValueReadsMixin,
    OntologyIdentifierReadsMixin,
):
    """Bounded ontology reads for one project."""

    def __init__(
        self,
        client: LodgeClient,
        project_id: str | uuid.UUID,
        *,
        summary_retry: SummaryRetryPolicy | None = None,
    ) -> None:
        if not project_id:
            raise OntologyRequestError("project_id is required.")
        self._client = client
        self._project_id = str(project_id)
        self._summary_retry = summary_retry or SummaryRetryPolicy()

    def _params(self, **query: Any) -> dict[str, Any]:
        params: dict[str, Any] = {"project_id": self._project_id}
        params.update({k: v for k, v in query.items() if v is not None and v != []})
        return params

    def _entity_path(self, entity_id: str, suffix: str = "") -> str:
        return f"/api/ontology/entities/{_uuid(entity_id, 'entity_id')}{suffix}"

    def list_entity_types(self, *, with_edit_locks: bool = False) -> list[Any]:
        """The project's entity types with their property definitions.

        With ``with_edit_locks``, each property Lodge cannot edit now carries
        ``read_only_reason``: saving it would be refused, so show it read-only.
        """
        result = self._client.get(
            f"/api/projects/{self._project_id}/ontology/effective",
            params={"with_edit_locks": "true"} if with_edit_locks else None,
        )
        return list((result or {}).get("entity_types") or [])

    def get_ontology_catalog(self) -> dict[str, Any]:
        """Entity and relationship types of every project the caller can read.

        Grouped by owning project under ``projects``, with property definitions
        and live ``entity_count`` per entity type. Read another project in place
        by passing its id to the entity reads; nothing is imported.
        """

        return self._client.get("/api/ontology/catalog")

    def list_entities(
        self,
        *,
        entity_type: Optional[str] = None,
        prop: Optional[Sequence[str]] = None,
        order_by: Optional[str] = None,
        fields: Optional[Sequence[str]] = None,
        snapshot_as_of: Optional[str] = None,
        snapshot_fields: Optional[Sequence[str]] = None,
        relationship_limit: Optional[int] = None,
        limit: Optional[int] = None,
        cursor: Optional[str] = None,
        offset: Optional[int] = None,
        include_all: Optional[bool] = None,
        include_total: Optional[bool] = None,
        view: Optional[EntityView] = None,
    ) -> dict[str, Any]:
        """One ordered page: items, has_more, next_cursor, next_offset and total."""

        projected = _strings(fields, "fields")
        temporal = _strings(snapshot_fields, "snapshot_fields")
        snapshot_time = _optional_iso(snapshot_as_of, "snapshot_as_of")
        if temporal and not snapshot_time:
            raise OntologyRequestError("snapshot_fields requires snapshot_as_of.")
        if snapshot_time and (not projected or view == "summary"):
            raise OntologyRequestError("snapshot_as_of requires fields and view=full.")
        if snapshot_time and snapshot_fields is not None and not temporal:
            raise OntologyRequestError("snapshot_fields must contain at least one field.")
        bounded = _integer(limit, "limit", 50, 1)
        start = _integer(offset, "offset", 0, 0)
        token = _text(cursor, "cursor")
        if token and start:
            raise OntologyRequestError("cursor and offset cannot be combined.")
        # Without ``fields`` every property comes back, and Lodge sends those in
        # smaller pages. Read as many as the caller asked for.
        in_parts = not projected and view != "summary" and MAX_FULL_PAGE < bounded <= MAX_PAGE

        def read_page(
            page_limit: int,
            page_cursor: Optional[str],
            page_offset: int,
            with_total: Optional[bool],
        ) -> dict[str, Any]:
            return self._client.get(
                "/api/ontology/entities/page",
                params=self._params(
                    entity_type=_text(entity_type, "entity_type"),
                    prop=_strings(prop, "prop"),
                    order_by=_text(order_by, "order_by"),
                    fields=projected,
                    snapshot_as_of=snapshot_time,
                    snapshot_fields=temporal,
                    relationship_limit=(
                        None
                        if relationship_limit is None
                        else _integer(relationship_limit, "relationship_limit", 0, 0)
                    ),
                    limit=page_limit,
                    cursor=page_cursor,
                    offset=page_offset or None,
                    include_all=include_all,
                    include_total=with_total,
                    view=_view(view),
                ),
            )

        result = read_page(MAX_FULL_PAGE if in_parts else bounded, token, start, include_total)
        total = result.get("total")
        items = list(result.get("items") or [])
        while (
            in_parts
            and len(items) < bounded
            and result.get("has_more") is True
            and result.get("next_cursor")
        ):
            result = read_page(
                min(MAX_FULL_PAGE, bounded - len(items)), result["next_cursor"], 0, None
            )
            items.extend(result.get("items") or [])
        has_more = result.get("has_more") is True
        effective = (
            bounded
            if in_parts
            else int(result.get("effective_limit", result.get("limit", bounded)))
        )
        return {
            "items": items,
            "limit": effective,
            "requested_limit": (
                bounded if in_parts else int(result.get("requested_limit", bounded))
            ),
            "effective_limit": effective,
            "offset": start,
            "has_more": has_more,
            "next_cursor": result.get("next_cursor"),
            "next_offset": start + len(items) if has_more and not token else None,
            "total": total,
        }

    def iter_entities(self, **options: Any) -> Any:
        """Yield every matching entity, following cursors until the last page."""

        cursor: Optional[str] = None
        while True:
            page = self.list_entities(cursor=cursor, **options)
            yield from page["items"]
            cursor = page["next_cursor"]
            if not page["has_more"] or not cursor:
                return

    def count_entities(
        self,
        *,
        entity_type: Optional[str] = None,
        prop: Optional[Sequence[str]] = None,
        include_all: Optional[bool] = None,
    ) -> int:
        result = self._client.get(
            "/api/ontology/entities/page",
            params=self._params(
                entity_type=_text(entity_type, "entity_type"),
                prop=_strings(prop, "prop"),
                include_all=include_all,
                include_total=True,
                view="summary",
                limit=1,
            ),
        )
        total = result.get("total")
        return int(total) if isinstance(total, int) else 0

    def get_entities(
        self,
        entity_ids: Sequence[str],
        *,
        fields: Optional[Sequence[str]] = None,
        view: Optional[EntityView] = None,
        include_all: bool = False,
    ) -> list[dict[str, Any]]:
        """Rows for the readable ids, in request order, then the survivors of merged ids.

        Use :meth:`resolve_entities` to learn what happened to every id.
        """

        return list(
            self.resolve_entities(entity_ids, fields=fields, view=view, include_all=include_all)[
                "items"
            ]
        )

    def resolve_entities(
        self,
        entity_ids: Sequence[str],
        *,
        fields: Optional[Sequence[str]] = None,
        view: Optional[EntityView] = None,
        include_all: bool = False,
    ) -> dict[str, Any]:
        """Rows plus one ``refs`` entry per requested id, so no id is silently dropped.

        Each ref has ``requested_id`` and a ``status``: ``live``; ``redirect``
        (the id was merged away, ``entity_id`` is the survivor and its row is in
        ``items``); ``tombstone`` (deleted, with ``reason``, ``successor_id`` when
        readable and ``deleted_at``); or ``not_found`` (nothing readable answers
        to the id: missing and hidden look the same).
        """

        result = self._client.post(
            "/api/ontology/entities/batch",
            params=self._params(),
            read=True,
            json_body={
                "entity_ids": _uuid_list(entity_ids, "entity_ids"),
                "fields": _strings(fields, "fields"),
                "view": _view(view) or "full",
                "include_all": include_all,
            },
        )
        return {
            "items": list(result.get("items") or []),
            "refs": list(result.get("refs") or []),
        }

    def search_entities(
        self,
        query: str,
        *,
        entity_types: Optional[Sequence[str]] = None,
        limit: Optional[int] = None,
        offset: Optional[int] = None,
        include_all: Optional[bool] = None,
    ) -> dict[str, Any]:
        needle = _text(query, "query")
        if not needle:
            raise OntologyRequestError("search_entities requires a query.")
        bounded = _integer(limit, "limit", 50, 1)
        start = _integer(offset, "offset", 0, 0)
        result = self._client.get(
            "/api/network/search",
            params=self._params(
                q=needle,
                entity_type=_strings(entity_types, "entity_types"),
                limit=bounded,
                offset=start,
                include_all=include_all,
            ),
        )
        return {
            "items": list(result.get("results") or []),
            "total": int(result.get("total") or 0),
            "limit": bounded,
            "offset": start,
            "has_more": result.get("has_more") is True,
            "next_offset": result.get("next_offset"),
        }

    def list_relationships(
        self,
        *,
        relationship_type: Optional[str] = None,
        limit: Optional[int] = None,
        offset: Optional[int] = None,
    ) -> dict[str, Any]:
        bounded = _integer(limit, "limit", 50, 1)
        start = _integer(offset, "offset", 0, 0)
        items = self._client.get(
            "/api/ontology/relationships",
            params=self._params(
                relationship_type=_text(relationship_type, "relationship_type"),
                limit=bounded + 1,
                offset=start,
            ),
        )
        return _page(list(items or []), bounded, start)

    def list_entity_relationships(
        self,
        entity_id: str,
        *,
        relationship_type: Optional[str] = None,
        valid_at: Any = None,
        valid_from: Any = None,
        valid_to: Any = None,
        limit: Optional[int] = None,
        offset: Optional[int] = None,
    ) -> dict[str, Any]:
        bounded = _integer(limit, "limit", 250, 1)
        start = _integer(offset, "offset", 0, 0)
        result = self._client.get(
            self._entity_path(entity_id, "/relationships"),
            params=self._params(
                relationship_type=_text(relationship_type, "relationship_type"),
                valid_at=_optional_iso(valid_at, "valid_at"),
                valid_from=_optional_iso(valid_from, "valid_from"),
                valid_to=_optional_iso(valid_to, "valid_to"),
                limit=bounded,
                offset=start,
            ),
        )
        items = list(result.get("relationships") or [])
        window = result.get("relationships_window") or {}
        has_more = window.get("has_more") is True
        return {
            "items": items,
            "total": int(window.get("total", len(items))),
            "limit": bounded,
            "offset": start,
            "has_more": has_more,
            "next_offset": start + len(items) if has_more else None,
            "valid_at": result.get("valid_at"),
            "valid_from": result.get("valid_from"),
            "valid_to": result.get("valid_to"),
        }

    def get_entities_relationships(
        self,
        entity_ids: Sequence[str],
        *,
        relationship_type: Optional[str] = None,
        valid_at: Any = None,
        valid_from: Any = None,
        valid_to: Any = None,
        limit_per_entity: Optional[int] = None,
        view: Optional[EntityView] = None,
    ) -> dict[str, Any]:
        result = self._client.post(
            "/api/ontology/entities/relationships/batch",
            params=self._params(),
            read=True,
            json_body={
                "entity_ids": _uuid_list(entity_ids, "entity_ids"),
                "relationship_type": _text(relationship_type, "relationship_type"),
                "valid_at": _optional_iso(valid_at, "valid_at"),
                "valid_from": _optional_iso(valid_from, "valid_from"),
                "valid_to": _optional_iso(valid_to, "valid_to"),
                "limit_per_entity": _integer(limit_per_entity, "limit_per_entity", 50, 1),
                "view": _view(view) or "full",
            },
        )
        return {
            "valid_at": result.get("valid_at"),
            "valid_from": result.get("valid_from"),
            "valid_to": result.get("valid_to"),
            "items": [
                {
                    "entity_id": item.get("entity_id"),
                    "items": list(item.get("relationships") or []),
                    "total": int((item.get("relationships_window") or {}).get("total", 0)),
                    "has_more": (item.get("relationships_window") or {}).get("has_more") is True,
                }
                for item in result.get("items") or []
            ],
        }

    def list_operational_objects(
        self,
        *,
        entity_type: Optional[str] = None,
        query: Optional[str] = None,
        limit: Optional[int] = None,
        offset: Optional[int] = None,
        include_type_counts: Optional[bool] = None,
        include_related: Optional[bool] = None,
        include_latest_run: Optional[bool] = None,
    ) -> dict[str, Any]:
        bounded = _integer(limit, "limit", 200, 1)
        start = _integer(offset, "offset", 0, 0)
        for name, flag in (
            ("include_type_counts", include_type_counts),
            ("include_related", include_related),
            ("include_latest_run", include_latest_run),
        ):
            if flag is not None and not isinstance(flag, bool):
                raise OntologyRequestError(f"{name} must be a boolean.")
        result = self._client.get(
            "/api/ontology/operational-runtime",
            params=self._params(
                entity_type=_text(entity_type, "entity_type"),
                query=_text(query, "query"),
                limit=bounded,
                offset=start,
                include_type_counts=include_type_counts,
                include_related=include_related,
                include_latest_run=include_latest_run,
            ),
        )
        return {
            "items": list(result.get("objects") or []),
            "object_types": list(result.get("object_types") or []),
            "limit": bounded,
            "offset": start,
            "has_more": result.get("has_more") is True,
            "next_offset": result.get("next_offset"),
            "total": result.get("total"),
        }

    def get_entity(
        self,
        entity_id: str,
        *,
        resolved_project_id: Optional[str] = None,
        relationship_limit: Optional[int] = None,
        facet_depth: Optional[int] = None,
        facet_limit: Optional[int] = None,
    ) -> dict[str, Any]:
        """One entity with its relationships.

        An id merged into another entity returns the survivor (``redirect`` is
        true and ``requested_id`` is the id asked for). A deleted id raises
        :class:`ApiError` with ``status`` 410, ``code`` ``entity_deleted`` and the
        tombstone (``reason``, ``successor_id``, ``deleted_at``) in ``body["detail"]``.
        """

        return self._client.get(
            self._entity_path(entity_id),
            params=self._params(
                resolved_project_id=_uuid(resolved_project_id, "resolved_project_id")
                if resolved_project_id is not None
                else None,
                relationship_limit=_integer(relationship_limit, "relationship_limit", 250, 1),
                facet_depth=_integer(facet_depth, "facet_depth", 4, 1),
                facet_limit=_integer(facet_limit, "facet_limit", 200, 1),
            ),
        )

    def get_entity_facets(
        self,
        *,
        include_all: Optional[bool] = None,
        top_values_limit: Optional[int] = None,
        include_property_stats: Optional[bool] = None,
        include_properties: Optional[bool] = None,
    ) -> Any:
        return self._client.get(
            "/api/ontology/entities/facets",
            params=self._params(
                include_all=include_all,
                top_values_limit=(
                    None
                    if top_values_limit is None
                    else _integer(top_values_limit, "top_values_limit", 10, 1)
                ),
                include_property_stats=include_property_stats,
                include_properties=include_properties,
            ),
        )

    def list_property_values(
        self,
        key: str,
        *,
        query: Optional[str] = None,
        limit: Optional[int] = None,
        offset: Optional[int] = None,
    ) -> Any:
        name = _text(key, "key")
        if not name:
            raise OntologyRequestError("key is required.")
        return self._client.get(
            "/api/ontology/entities/property-values",
            params=self._params(
                key=name,
                q=_text(query, "query"),
                limit=_integer(limit, "limit", 50, 1),
                offset=_integer(offset, "offset", 0, 0),
            ),
        )

    def get_entity_document_citations(self, entity_id: str) -> dict[str, Any]:
        """The cited document passages behind an entity's property values.

        ``properties`` maps each property name to its citations (document,
        page, exact quote, verification). Citations of documents the caller may
        not open are counted in ``withheld_count`` and left out. ``complete`` is
        false when the entity has more citations than one read returns.
        """

        return self._client.get(
            self._entity_path(entity_id, "/document-citations"), params=self._params()
        )

    def get_entity_lifecycle(self, entity_id: str, *, history_limit: Optional[int] = None) -> Any:
        return self._client.get(
            self._entity_path(entity_id, "/lifecycle"),
            params=self._params(history_limit=_integer(history_limit, "history_limit", 50, 1)),
        )


__all__ = ["EntityView", "Granularity", "OntologyReads", "OntologyRequestError"]
