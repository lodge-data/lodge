"""Source-scoped canonical entity reuse for projection read models."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import func, text
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.identity_resolution.person_types import (
    PERSON_LIKE_ENTITY_TYPES,
    is_person_like_entity_type,
)
from backend.modules.ontology.source_entities.identifier_guard import (
    hard_identifier_conflicts_entity,
)


@dataclass(frozen=True)
class SourceScopedDuplicateBlock:
    project_id: uuid.UUID
    tenant_id: uuid.UUID | None
    entity_type: str
    source_asset_id: uuid.UUID
    write_scope: str
    normalized_name: str
    entity_ids: tuple[uuid.UUID, ...]


def reusable_same_document_entity(
    session: Session,
    contribution: OntologyEntityContribution,
) -> Entity | None:
    """Return a same-document exact-name entity that is safe to reuse.

    This is intentionally narrower than entity resolution. It prevents duplicate
    canonical read-model rows produced by repeated non-person mentions in one
    document while preserving the contract rule that person-like same-name rows
    are never auto-merged without hard identity evidence.
    """

    if contribution.source_asset_kind != AssetKind.DOCUMENT.value:
        return None
    if contribution.source_asset_id is None or not contribution.write_scope:
        return None
    if is_person_like_entity_type(contribution.entity_type):
        return None

    stmt = (
        select(Entity)
        .where(col(Entity.project_id) == contribution.project_id)
        .where(col(Entity.entity_type) == contribution.entity_type)
        .where(col(Entity.source_asset_kind) == contribution.source_asset_kind)
        .where(col(Entity.source_asset_id) == contribution.source_asset_id)
        .where(col(Entity.write_scope) == contribution.write_scope)
        .where(
            func.lower(func.trim(Entity.canonical_name))
            == contribution.entity_name.strip().lower()
        )
        .where(col(Entity.archived_at).is_(None))
        .order_by(col(Entity.created_at).asc(), col(Entity.id).asc())
    )
    if contribution.tenant_id is None:
        stmt = stmt.where(col(Entity.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(Entity.tenant_id) == contribution.tenant_id)

    for entity in session.scalars(stmt):
        if hard_identifier_conflicts_entity(session, contribution=contribution, entity=entity):
            continue
        return entity
    return None


def document_projection_duplicate_blocks(
    session: Session,
    *,
    project: Project,
    limit: int | None = None,
) -> list[SourceScopedDuplicateBlock]:
    """Return safe same-document duplicate blocks in the active entity read model."""

    rows = session.execute(
        text(
            """
            SELECT
                e.project_id,
                e.tenant_id,
                e.entity_type,
                e.source_asset_id,
                e.write_scope,
                lower(trim(e.canonical_name)) AS normalized_name,
                array_agg(e.id ORDER BY e.created_at ASC, e.id ASC) AS entity_ids
            FROM entities e
            WHERE e.project_id = :project_id
              AND e.tenant_id IS NOT DISTINCT FROM :tenant_id
              AND e.archived_at IS NULL
              AND e.source_asset_kind = 'document'
              AND e.source_asset_id IS NOT NULL
              AND e.write_scope IS NOT NULL
              AND NOT e.entity_type = ANY(:person_like_types)
            GROUP BY
                e.project_id,
                e.tenant_id,
                e.entity_type,
                e.source_asset_id,
                e.write_scope,
                lower(trim(e.canonical_name))
            HAVING count(*) > 1
            ORDER BY count(*) DESC, e.entity_type ASC, normalized_name ASC
            LIMIT coalesce(:limit, 2147483647)
            """
        ),
        {
            "project_id": project.id,
            "tenant_id": project.tenant_id,
            "person_like_types": list(PERSON_LIKE_ENTITY_TYPES),
            "limit": limit,
        },
    ).mappings()
    return [
        SourceScopedDuplicateBlock(
            project_id=row["project_id"],
            tenant_id=row["tenant_id"],
            entity_type=str(row["entity_type"]),
            source_asset_id=row["source_asset_id"],
            write_scope=str(row["write_scope"]),
            normalized_name=str(row["normalized_name"]),
            entity_ids=tuple(row["entity_ids"]),
        )
        for row in rows
    ]


__all__ = [
    "SourceScopedDuplicateBlock",
    "document_projection_duplicate_blocks",
    "reusable_same_document_entity",
]
