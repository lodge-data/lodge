"""What an agent may disclose about project records it reads.

An agent run reads on the governed connection of the person who started it, so
row-level security already hides records that person cannot read. Putting a
record into a prompt, tool result, citation or error is also the ``agent``
operation, which a rule can restrict separately: a whole record, or single
fields of it. Every helper here answers for a whole batch in a fixed number of
statements, and a refused record is reported exactly like a missing one.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Final

from sqlmodel import Session

AGENT_OPERATION: Final = "agent"
#: Field name under which an entity's context summary is classified.
CONTEXT_SUMMARY_FIELD = "__lodge_context_summary__"


def agent_hidden_ids(
    session: Session, project_id: uuid.UUID, kind: Any, ids: Iterable[uuid.UUID]
) -> set[uuid.UUID]:
    """Ids of ``kind`` the agent must treat as missing (invisible or agent-denied)."""
    from backend.modules.permissions.data_access.record_admission import hidden_ids

    return hidden_ids(session, project_id, kind, ids, AGENT_OPERATION)


def agent_withheld_fields(
    session: Session, project_id: uuid.UUID, kind: Any, ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, frozenset[str]]:
    """Per record, the field names whose values the agent may not disclose."""
    from backend.modules.permissions.data_access.record_admission import withheld_fields

    return withheld_fields(session, project_id, kind, ids, AGENT_OPERATION)


def without_fields(properties: Mapping[str, Any] | None, names: frozenset[str]) -> dict[str, Any]:
    """``properties`` minus the withheld names, with no trace of what was removed."""
    return {key: value for key, value in (properties or {}).items() if key not in names}


def agent_entity_views(
    session: Session, project_id: uuid.UUID, entities: Sequence[Any]
) -> dict[uuid.UUID, dict[str, Any]]:
    """Display rows for the entities the agent may disclose, keyed by id.

    Each row carries the open property values plus the restricted values the
    person may read, minus the fields the ``agent`` operation withholds, whose
    names are under ``withheld_fields`` for the caller's own filtering and are
    never part of a payload. An entity the agent may not disclose has no row.
    """
    from backend.modules.assets.types import AssetKind
    from backend.modules.permissions.data_access.property_values import attach_readable_values

    hidden = agent_hidden_ids(session, project_id, AssetKind.ENTITY, [e.id for e in entities])
    shown = [entity for entity in entities if entity.id not in hidden]
    rows = [
        {
            "id": entity.id,
            "entity_type": entity.entity_type,
            "canonical_name": entity.canonical_name,
            "aliases": list(entity.aliases or []),
            "properties": dict(entity.properties or {}),
            "mention_count": entity.mention_count or 0,
            "source_documents": list(entity.source_documents or []),
            "context_summary": entity.context_summary or "",
        }
        for entity in shown
    ]
    if not rows:
        return {}
    attach_readable_values(session, AssetKind.ENTITY, rows)
    withheld = agent_withheld_fields(session, project_id, AssetKind.ENTITY, [e.id for e in shown])
    for row in rows:
        names = withheld.get(row["id"], frozenset())
        if CONTEXT_SUMMARY_FIELD in names:
            row["context_summary"] = ""
        row["properties"] = without_fields(row["properties"], names)
        row["withheld_fields"] = names
    from backend.core.agent.pipeline_read_evidence import record_sources

    record_sources(
        session,
        project_id,
        [
            {
                "asset_kind": "entity",
                "asset_id": str(row["id"]),
                "properties": [
                    *row["properties"],
                    *([CONTEXT_SUMMARY_FIELD] if row["context_summary"] else []),
                ],
            }
            for row in rows
        ],
    )
    return {row["id"]: row for row in rows}


__all__ = [
    "AGENT_OPERATION",
    "CONTEXT_SUMMARY_FIELD",
    "agent_entity_views",
    "agent_hidden_ids",
    "agent_withheld_fields",
    "without_fields",
]
