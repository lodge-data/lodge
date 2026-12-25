"""Paged, temporal canonical relationship reads for one entity.

The single-entity window is the batch window asked for one id: same candidate
shapes (physical rows and bundled observations), same scope, marking, review,
valid-time and type predicates, same ordering.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.modules.ontology.read_models.revision_entity_relationship_windows import (
    canonical_relationship_windows_for_entities,
)
from backend.modules.ontology.read_models.revision_sql import CanonicalRelationshipRow
from backend.modules.permissions.data_access.rules import AccessOperation


def canonical_relationship_window_for_entity(
    session: Session,
    entity_id: uuid.UUID,
    *,
    operation: AccessOperation = "read",
    limit: int | None = None,
    offset: int = 0,
    as_of: datetime | None = None,
    valid_from: datetime | None = None,
    valid_to: datetime | None = None,
    relationship_type: str | None = None,
) -> tuple[uuid.UUID | None, list[CanonicalRelationshipRow], int]:
    """Return ``(canonical_entity_id, page rows, total)``; ``(None, [], 0)`` if unknown."""

    entity = session.get(Entity, entity_id)
    if entity is None:
        return None, [], 0
    window = canonical_relationship_windows_for_entities(
        session,
        project_id=entity.project_id,
        tenant_id=entity.tenant_id,
        entity_ids=[entity_id],
        limit_per_entity=limit,
        offset_per_entity=offset,
        operation=operation,
        as_of=as_of,
        valid_from=valid_from,
        valid_to=valid_to,
        relationship_type=relationship_type,
    )[entity_id]
    return window.canonical_entity_id, window.rows, window.total


def canonical_relationship_rows_for_entity(
    session: Session,
    entity_id: uuid.UUID,
    *,
    operation: AccessOperation = "read",
    limit: int | None = None,
    offset: int = 0,
    as_of: datetime | None = None,
    valid_from: datetime | None = None,
    valid_to: datetime | None = None,
    relationship_type: str | None = None,
) -> tuple[uuid.UUID | None, list[CanonicalRelationshipRow]]:
    canonical_entity_id, rows, _total = canonical_relationship_window_for_entity(
        session,
        entity_id,
        operation=operation,
        limit=limit,
        offset=offset,
        as_of=as_of,
        valid_from=valid_from,
        valid_to=valid_to,
        relationship_type=relationship_type,
    )
    return canonical_entity_id, rows


__all__ = [
    "canonical_relationship_rows_for_entity",
    "canonical_relationship_window_for_entity",
]
