"""Relationship traversal mixed into :class:`OntologyReads`.

A walk over a graph neighbourhood (a lineage, an org chart, a supply chain) is
one request: the server expands the frontier one depth at a time under the same
visibility rules as every relationship read.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal, Optional, Sequence

from lodge_sdk.ontology_validation import (
    OntologyRequestError,
    _integer,
    _optional_iso,
    _strings,
    _uuid_list,
    _view,
)

if TYPE_CHECKING:
    from lodge_sdk.client import LodgeClient

Direction = Literal["out", "in", "both"]


class OntologyTraversalReadsMixin:
    """Relationship traversal for :class:`lodge_sdk.ontology.OntologyReads`."""

    if TYPE_CHECKING:
        _client: LodgeClient

        def _params(self, **query: Any) -> dict[str, Any]: ...

    def traverse_relationships(
        self,
        start_entity_ids: Sequence[str],
        *,
        relationship_types: Sequence[str],
        direction: Optional[Direction] = None,
        max_depth: Optional[int] = None,
        max_edges: Optional[int] = None,
        entity_types: Optional[Sequence[str]] = None,
        include_entities: Optional[bool] = None,
        view: Optional[Literal["full", "summary"]] = None,
        valid_at: Any = None,
        valid_from: Any = None,
        valid_to: Any = None,
    ) -> dict[str, Any]:
        """Walk relationships from ``start_entity_ids`` transitively, in one request.

        ``relationship_types`` is the allowlist of types walked and returned.
        ``direction`` is ``out`` (source to target, the default), ``in`` or
        ``both``. ``max_depth`` (1..8) and ``max_edges`` (1..5000) bound the walk;
        the result says when one of them stopped it (``truncated`` and
        ``truncated_reason``). Each edge carries the ``depth`` that found it.
        """

        types = _strings(relationship_types, "relationship_types")
        if not types:
            raise OntologyRequestError("relationship_types must name at least one type.")
        if direction is not None and direction not in ("out", "in", "both"):
            raise OntologyRequestError("direction must be out, in or both.")
        if include_entities is not None and not isinstance(include_entities, bool):
            raise OntologyRequestError("include_entities must be a boolean.")
        body: dict[str, Any] = {
            "start_entity_ids": _uuid_list(start_entity_ids, "start_entity_ids"),
            "relationship_types": types,
            "direction": direction,
            "max_depth": None if max_depth is None else _integer(max_depth, "max_depth", 1, 1),
            "max_edges": None if max_edges is None else _integer(max_edges, "max_edges", 1, 1),
            "entity_types": None
            if entity_types is None
            else _strings(entity_types, "entity_types"),
            "include_entities": include_entities,
            "view": _view(view),
            "valid_at": _optional_iso(valid_at, "valid_at"),
            "valid_from": _optional_iso(valid_from, "valid_from"),
            "valid_to": _optional_iso(valid_to, "valid_to"),
        }
        result = self._client.post(
            "/api/ontology/relationships/traverse",
            params=self._params(),
            read=True,
            json_body={key: value for key, value in body.items() if value is not None},
        )
        reason = result.get("truncated_reason")
        return {
            "start_entity_ids": [str(value) for value in result.get("start_entity_ids") or []],
            "edges": list(result.get("edges") or []),
            "entities": [
                {
                    "id": str(entity.get("id")),
                    "entity_type": entity.get("entity_type"),
                    "canonical_name": entity.get("canonical_name"),
                    "depth": int(entity.get("depth") or 0),
                }
                for entity in result.get("entities") or []
            ],
            "depth_reached": int(result.get("depth_reached") or 0),
            "truncated": result.get("truncated") is True,
            "truncated_reason": reason if reason in ("max_edges", "max_depth") else None,
        }
