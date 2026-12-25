"""The parts of ``query_ontology`` results the agent may disclose.

``query_ontology`` reads through the shared ontology readers with the ``agent``
operation on the person's governed connection, so records the person cannot
read or the agent may not use never arrive. These helpers render the page:
each entity keeps only the values the agent may disclose, and withheld fields
leave the payload without a trace.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping
from typing import Any

from sqlmodel import Session

from backend.core.agent.agent_disclosure import agent_entity_views


def agent_page(
    session: Session,
    project_id: uuid.UUID,
    page_at: Callable[[int], list[Any]],
    *,
    limit: int,
    offset: int,
    filtered_fields: frozenset[str] = frozenset(),
) -> tuple[list[Any], dict[uuid.UUID, dict[str, Any]], bool, int]:
    """One page of entities the agent may disclose, and their display views.

    ``page_at(cursor)`` returns up to ``limit + 1`` entities of the unfiltered
    listing from ``cursor``. An entity matched on a field the agent may not
    disclose (one of ``filtered_fields``) is left out, or the match itself
    would reveal the value. Withheld entities never shorten a page or decide
    ``has_more``: further rows are read until ``limit`` disclosable entities
    are found and one more decides whether the listing continues. Offsets index
    the unfiltered listing, so the next page starts where this one stopped.
    """
    entities: list[Any] = []
    views: dict[uuid.UUID, dict[str, Any]] = {}
    cursor = next_offset = offset
    while True:
        batch = page_at(cursor)
        batch_views = {
            entity_id: view
            for entity_id, view in agent_entity_views(session, project_id, batch).items()
            if not view["withheld_fields"] & filtered_fields
        }
        for index, entity in enumerate(batch):
            if entity.id not in batch_views:
                continue
            if len(entities) == limit:
                return entities, views, True, next_offset
            entities.append(entity)
            views[entity.id] = batch_views[entity.id]
            next_offset = cursor + index + 1
        if len(batch) <= limit:
            return entities, views, False, next_offset
        cursor += len(batch)


def entity_entry(view: Mapping[str, Any]) -> dict[str, Any]:
    """The agent-facing shape of one entity view."""
    return {
        "id": str(view["id"]),
        "name": view["canonical_name"],
        "type": view["entity_type"],
        "aliases": list(view["aliases"])[:5],
        "properties": dict(view["properties"]),
        "mentions": view["mention_count"],
        "sources": len(view["source_documents"]),
        "context": (view["context_summary"] or "")[:200],
    }


def timeseries_not_found(property_name: str) -> dict[str, Any]:
    """The answer for a series the agent may not read, identical to a missing one."""
    from backend.modules.ontology.timeseries.definitions import timeseries_property_not_found

    return {"error": timeseries_property_not_found(property_name), "kind": "not_found"}


__all__ = [
    "agent_page",
    "entity_entry",
    "timeseries_not_found",
]
