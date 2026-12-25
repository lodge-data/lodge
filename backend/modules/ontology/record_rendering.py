"""Serialize governed ontology records for one operation.

Records reach this module through a governed read, so row-level security has
already withheld every record the caller cannot read and moved every protected
value into ``entity_restricted_properties``. Rendering therefore:

1. serializes the record's public fields,
2. rejoins the protected values the caller may read (one policed query per
   batch), and
3. for a non-read operation, or any public read, drops the fields that
   operation may not use and the records it refuses as a whole (one probe per
   batch).

A withheld value is absent, never a placeholder: there is no sentinel that a
writer could forge or a form could submit back over the real value.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from sqlmodel import Session

from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.property_values import attach_readable_values
from backend.modules.permissions.data_access.record_admission import (
    operation_denials,
    required_operations,
)
from backend.modules.permissions.data_access.rules import AccessOperation


def entity_fields(entity: Any) -> dict[str, Any]:
    """The public fields of an entity row, without protected values."""

    return {
        "id": getattr(entity, "id", None),
        "entity_type": getattr(entity, "entity_type", None),
        "canonical_name": getattr(entity, "canonical_name", None),
        "aliases": list(getattr(entity, "aliases", None) or []),
        "properties": dict(getattr(entity, "properties", None) or {}),
        "mention_count": getattr(entity, "mention_count", 0),
        "source_documents": list(getattr(entity, "source_documents", None) or []),
        "context_summary": getattr(entity, "context_summary", None) or "",
    }


def relationship_fields(relationship: Any) -> dict[str, Any]:
    """The public fields of a relationship row, without protected values."""

    return {
        "id": getattr(relationship, "id", None),
        "from_entity_id": getattr(relationship, "from_entity_id", None),
        "to_entity_id": getattr(relationship, "to_entity_id", None),
        "relationship_type": getattr(relationship, "relationship_type", None),
        "valid_from": getattr(relationship, "valid_from", None),
        "valid_to": getattr(relationship, "valid_to", None),
        "properties": dict(getattr(relationship, "properties", None) or {}),
        "source_chunk_id": getattr(relationship, "source_chunk_id", None),
    }


def admit_rendered(
    session: Session,
    kind: AssetKind,
    project_id: uuid.UUID,
    rows: list[dict[str, Any]],
    *,
    operation: AccessOperation = "read",
    fields: Sequence[str] = (),
    foldable_members: Mapping[uuid.UUID, list[uuid.UUID]] | None = None,
) -> list[dict[str, Any]]:
    """Rejoin readable protected values, then apply ``operation``'s refusals.

    ``rows`` carry ``id`` and ``properties``. ``fields`` limits the rejoined
    protected values to the named properties (empty: all). Rows refused as a
    whole are removed; refused fields are removed from ``properties``. Order is
    preserved.
    """

    if not rows:
        return rows
    attach_readable_values(
        session, kind, rows, fields=fields, foldable_members=foldable_members
    )
    if not required_operations(operation):
        return rows
    ids = [uuid.UUID(str(row["id"])) for row in rows]
    denied = operation_denials(session, project_id, kind, ids, operation)
    admitted: list[dict[str, Any]] = []
    for row in rows:
        refused = denied.get(uuid.UUID(str(row["id"])), frozenset())
        if "" in refused:
            continue
        if refused:
            row["properties"] = {
                name: value
                for name, value in (row.get("properties") or {}).items()
                if name not in refused
            }
            # The generated summary can quote any property, so it is withheld
            # whenever one of its source properties is refused.
            if "context_summary" in row:
                row["context_summary"] = ""
        admitted.append(row)
    if operation == "agent":
        from backend.core.agent.pipeline_read_evidence import record_sources

        record_sources(
            session,
            project_id,
            [
                {
                    "asset_kind": kind.value,
                    "asset_id": str(row["id"]),
                    "properties": [
                        *(row.get("properties") or {}),
                        *(["__lodge_context_summary__"] if row.get("context_summary") else []),
                    ],
                }
                for row in admitted
            ],
        )
    return admitted


def render_entities(
    session: Session,
    project_id: uuid.UUID,
    entities: Sequence[Any],
    *,
    operation: AccessOperation = "read",
    foldable_members: Mapping[uuid.UUID, list[uuid.UUID]] | None = None,
) -> list[dict[str, Any]]:
    """Entities as dicts for ``operation``; refused records are omitted."""

    return admit_rendered(
        session,
        AssetKind.ENTITY,
        project_id,
        [entity_fields(entity) for entity in entities],
        operation=operation,
        foldable_members=foldable_members,
    )


def render_entity(
    session: Session,
    entity: Any,
    *,
    operation: AccessOperation = "read",
) -> dict[str, Any] | None:
    """One entity as a dict for ``operation``; ``None`` when refused as a whole."""

    rendered = render_entities(session, entity.project_id, [entity], operation=operation)
    return rendered[0] if rendered else None


def render_relationships(
    session: Session,
    project_id: uuid.UUID,
    relationships: Sequence[Any],
    *,
    operation: AccessOperation = "read",
) -> list[dict[str, Any]]:
    """Relationships as dicts for ``operation``; refused records are omitted."""

    return admit_rendered(
        session,
        AssetKind.RELATIONSHIP,
        project_id,
        [relationship_fields(relationship) for relationship in relationships],
        operation=operation,
    )


def render_relationship(
    session: Session,
    relationship: Any,
    *,
    operation: AccessOperation = "read",
) -> dict[str, Any] | None:
    """One relationship as a dict for ``operation``; ``None`` when refused."""

    rendered = render_relationships(
        session, relationship.project_id, [relationship], operation=operation
    )
    return rendered[0] if rendered else None


__all__ = [
    "admit_rendered",
    "entity_fields",
    "relationship_fields",
    "render_entities",
    "render_entity",
    "render_relationship",
    "render_relationships",
]
