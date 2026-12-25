"""Governed endpoint-entity loading for ontology read models."""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.record_admission import (
    operation_denials,
    required_operations,
)
from backend.modules.permissions.data_access.rules import AccessOperation


def entities_by_id(
    session: Session,
    entity_ids: set[uuid.UUID],
    *,
    operation: AccessOperation = "read",
    project_id: uuid.UUID | None = None,
    tenant_id: uuid.UUID | None = None,
    compact: bool = False,
) -> dict[uuid.UUID, Entity]:
    """Load endpoint entities with identity-only and full-read modes.

    Row-level security on the caller's governed session withholds endpoints the
    caller cannot read. A non-read ``operation`` (or a public read) also drops
    endpoints that operation refuses as a whole, in one probe per project.
    Compact adjacency windows select only the fields endpoint briefs need; the
    full mode remains the fallback for detail reads and callers without project
    scope.
    """
    if not entity_ids:
        return {}
    rows: list[Entity]
    if compact:
        if project_id is None:
            raise ValueError("compact endpoint reads require project scope")
        rows = [
            Entity.model_construct(
                id=row["id"],
                project_id=row["project_id"],
                tenant_id=row["tenant_id"],
                entity_type=row["entity_type"],
                canonical_name=row["canonical_name"],
                properties={},
            )
            for row in session.execute(
                text(
                    """
                    SELECT id, project_id, tenant_id, entity_type, canonical_name
                    FROM entities
                    WHERE id = ANY(CAST(:entity_ids AS uuid[]))
                      AND archived_at IS NULL
                      AND project_id = :project_id
                      AND tenant_id IS NOT DISTINCT FROM CAST(:tenant_id AS uuid)
                    """
                ),
                {
                    "entity_ids": list(entity_ids),
                    "project_id": project_id,
                    "tenant_id": tenant_id,
                },
            ).mappings()
        ]
    else:
        rows = list(
            session.exec(
                select(Entity)
                .where(col(Entity.id).in_(tuple(entity_ids)))
                .where(col(Entity.archived_at).is_(None))
            ).all()
        )
    refused: set[uuid.UUID] = set()
    if required_operations(operation):
        by_project: dict[uuid.UUID, list[uuid.UUID]] = {}
        for row in rows:
            by_project.setdefault(row.project_id, []).append(row.id)
        for owner, ids in by_project.items():
            refused.update(
                target
                for target, names in operation_denials(
                    session, owner, AssetKind.ENTITY, ids, operation
                ).items()
                if "" in names
            )
    return {row.id: row for row in rows if row.id not in refused}


__all__ = ["entities_by_id"]
