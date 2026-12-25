"""Document-level attribution for entity extraction outputs."""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable

from sqlmodel import Session, col, delete, select

from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.assets.edges import AssetEdge
from backend.models.base import utcnow
from backend.models.knowledge.entities import (
    ARCHIVE_REASON_SOURCE_REMOVED,
    Entity,
    EntityRelationship,
)
from backend.models.knowledge.entity_document_contributions import EntityDocumentContribution
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.modules.assets import AssetKind
from backend.modules.ontology.foreign_inbound import (
    SOURCE_DOCUMENT_REMOVED_REASON,
    tombstone_archived_with_inbound_links,
)
from backend.modules.ontology.projection.contract import (
    ProjectionEnvelope,
    projection_column_values,
    require_projection_envelope,
)
from backend.modules.ontology.resolution.helpers import (
    supersede_open_decisions_for_inactivated_entities,
)


def _tenant_filter(stmt, tenant_id: uuid.UUID | None):
    if tenant_id is None:
        return stmt.where(col(EntityDocumentContribution.tenant_id).is_(None))
    return stmt.where(col(EntityDocumentContribution.tenant_id) == tenant_id)


def record_entity_document_contribution(
    session: Session,
    *,
    project_id: uuid.UUID,
    document_id: uuid.UUID | None,
    entity_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    mention_count: int = 1,
    projection_envelope: ProjectionEnvelope | None = None,
) -> EntityDocumentContribution | None:
    if document_id is None or mention_count <= 0:
        return None
    projection_envelope = require_projection_envelope(projection_envelope)
    stmt = (
        select(EntityDocumentContribution)
        .where(col(EntityDocumentContribution.document_id) == document_id)
        .where(col(EntityDocumentContribution.entity_id) == entity_id)
        .where(col(EntityDocumentContribution.relationship_id).is_(None))
    )
    stmt = _tenant_filter(stmt, tenant_id)
    row = session.scalars(stmt).one_or_none()
    if row is None:
        row = EntityDocumentContribution(
            tenant_id=tenant_id,
            project_id=project_id,
            document_id=document_id,
            entity_id=entity_id,
            mention_count=mention_count,
            **projection_column_values(
                projection_envelope,
                output_locator={"properties": ["canonical_name"]},
            ),
        )
    else:
        row.mention_count = (row.mention_count or 0) + mention_count
        for key, value in projection_column_values(
            projection_envelope,
            output_locator={"properties": ["canonical_name"]},
        ).items():
            setattr(row, key, value)
    session.add(row)
    return row


def record_relationship_document_contribution(
    session: Session,
    *,
    project_id: uuid.UUID,
    document_id: uuid.UUID | None,
    relationship_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    projection_envelope: ProjectionEnvelope | None = None,
) -> EntityDocumentContribution | None:
    if document_id is None:
        return None
    projection_envelope = require_projection_envelope(projection_envelope)
    stmt = (
        select(EntityDocumentContribution)
        .where(col(EntityDocumentContribution.document_id) == document_id)
        .where(col(EntityDocumentContribution.relationship_id) == relationship_id)
        .where(col(EntityDocumentContribution.entity_id).is_(None))
    )
    stmt = _tenant_filter(stmt, tenant_id)
    row = session.scalars(stmt).one_or_none()
    if row is None:
        row = EntityDocumentContribution(
            tenant_id=tenant_id,
            project_id=project_id,
            document_id=document_id,
            relationship_id=relationship_id,
            mention_count=0,
            **projection_column_values(
                projection_envelope,
                output_locator={"relationship_id": str(relationship_id)},
            ),
        )
        session.add(row)
    else:
        for key, value in projection_column_values(
            projection_envelope,
            output_locator={"relationship_id": str(relationship_id)},
        ).items():
            setattr(row, key, value)
        session.add(row)
    return row


def cleanup_document_entity_contributions(
    session: Session,
    *,
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> dict[str, int]:
    """Remove one document's prior entity extraction contribution."""
    stmt = select(EntityDocumentContribution).where(
        col(EntityDocumentContribution.document_id) == document_id,
        col(EntityDocumentContribution.project_id) == project_id,
    )
    stmt = _tenant_filter(stmt, tenant_id)
    rows = list(session.scalars(stmt).all())
    source_contributions_deleted = _delete_document_source_entity_contributions(
        session,
        project_id=project_id,
        document_id=document_id,
        tenant_id=tenant_id,
    )
    if not rows:
        cleanup = _cleanup_legacy_document_contributions(
            session,
            project_id=project_id,
            document_id=document_id,
            tenant_id=tenant_id,
        )
        cleanup["source_contributions_deleted"] = source_contributions_deleted
        return cleanup

    from backend.core.ontology.provenance.properties import delete_document_property_provenance

    # Deferred import: backend.core must not import backend.modules at module
    # import time.
    from backend.modules.ontology.operations.object_state import (
        delete_branch_relationship,
        ensure_branch_entity,
    )

    delete_document_property_provenance(
        session,
        document_id=document_id,
        tenant_id=tenant_id,
    )

    relationship_ids = [r.relationship_id for r in rows if r.relationship_id is not None]
    relationships_deleted = 0
    if relationship_ids:
        for relationship_id in relationship_ids:
            other_stmt = (
                select(EntityDocumentContribution.id)
                .where(col(EntityDocumentContribution.relationship_id) == relationship_id)
                .where(col(EntityDocumentContribution.document_id) != document_id)
                .limit(1)
            )
            other_stmt = _tenant_filter(other_stmt, tenant_id)
            if session.execute(other_stmt).first() is not None:
                continue
            rel = visible_scoped_row_or_none(session, EntityRelationship, relationship_id)
            if rel is not None:
                # A branch may not delete an edge it inherited; the helper
                # records the retirement against Main's logical id instead.
                delete_branch_relationship(session, rel)
                relationships_deleted += 1

    mentions_by_entity: dict[uuid.UUID, int] = defaultdict(int)
    for row in rows:
        if row.entity_id is not None:
            mentions_by_entity[row.entity_id] += max(0, row.mention_count or 0)

    archived = 0
    doc_ref = str(document_id)
    supported = _supported_without_document(
        session, project_id=project_id, document_id=document_id, entity_ids=mentions_by_entity
    )
    orphaned_entity_ids: list[uuid.UUID] = []
    for entity_id, decrement in mentions_by_entity.items():
        entity = visible_scoped_row_or_none(session, Entity, entity_id)
        if entity is None or entity.project_id != project_id:
            continue
        entity = ensure_branch_entity(session, entity)
        docs = [d for d in (entity.source_documents or []) if d != doc_ref]
        entity.source_documents = docs
        entity.mention_count = max(0, (entity.mention_count or 0) - decrement)
        if not docs and entity_id not in supported:
            _archive_unsourced(entity)
            archived += 1
            orphaned_entity_ids.append(entity.id)
        session.add(entity)
    for survivor in _survivors_left_without_sources(
        session, project_id=project_id, document_id=document_id, member_ids=mentions_by_entity
    ):
        survivor = ensure_branch_entity(session, survivor)
        if survivor.archived_at is not None:
            continue
        _archive_unsourced(survivor)
        archived += 1
        orphaned_entity_ids.append(survivor.id)
        session.add(survivor)
    supersede_open_decisions_for_inactivated_entities(
        session,
        entity_ids=orphaned_entity_ids,
        note="superseded because the entity lost its last source document",
    )
    session.flush()
    tombstone_archived_with_inbound_links(
        session, project_id, orphaned_entity_ids, reason=SOURCE_DOCUMENT_REMOVED_REASON
    )

    edge_stmt = (
        delete(AssetEdge)
        .where(col(AssetEdge.upstream_kind) == AssetKind.DOCUMENT.value)
        .where(col(AssetEdge.upstream_id) == document_id)
        .where(col(AssetEdge.downstream_kind) == AssetKind.ENTITY.value)
    )
    if tenant_id is None:
        edge_stmt = edge_stmt.where(col(AssetEdge.tenant_id).is_(None))
    else:
        edge_stmt = edge_stmt.where(col(AssetEdge.tenant_id) == tenant_id)
    session.execute(edge_stmt)

    session.execute(
        delete(EntityDocumentContribution).where(
            col(EntityDocumentContribution.id).in_([r.id for r in rows])
        )
    )
    return {
        "entities_cleaned": len(mentions_by_entity),
        "relationships_deleted": relationships_deleted,
        "entities_archived": archived,
        "source_contributions_deleted": int(source_contributions_deleted),
        "legacy": 0,
    }


def _archive_unsourced(entity: Entity) -> None:
    # A record archived earlier, as by a merge, keeps its reason.
    if entity.archived_at is None:
        entity.archived_reason = ARCHIVE_REASON_SOURCE_REMOVED
    entity.archived_at = utcnow()


def _supported_without_document(
    session: Session,
    *,
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    entity_ids: Iterable[uuid.UUID],
) -> set[uuid.UUID]:
    """Of these, the merged records that another record in their group still supports."""
    # Deferred import: backend.core must not import the resolution package at
    # module import time.
    from backend.modules.ontology.identity_resolution.revisions.survivor_sources import (
        RemovedSource,
        survivors_with_sources,
    )

    return survivors_with_sources(
        session,
        project_id=project_id,
        entity_ids=entity_ids,
        removed=RemovedSource(document_ids=(document_id,)),
    )


def _survivors_left_without_sources(
    session: Session,
    *,
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    member_ids: Iterable[uuid.UUID],
) -> list[Entity]:
    """Merged records whose last remaining source was this document, through a member."""
    from backend.modules.ontology.identity_resolution.revisions.survivor_sources import (
        RemovedSource,
        survivors_left_without_sources,
    )

    found = (
        visible_scoped_row_or_none(session, Entity, survivor_id)
        for survivor_id in survivors_left_without_sources(
            session,
            project_id=project_id,
            member_ids=member_ids,
            removed=RemovedSource(document_ids=(document_id,)),
        )
    )
    # A survivor still listing another document keeps the rule its own rows use.
    return [
        entity
        for entity in found
        if entity is not None and not set(entity.source_documents or []) - {str(document_id)}
    ]


def _cleanup_legacy_document_contributions(
    session: Session,
    *,
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> dict[str, int]:
    """Best-effort cleanup for rows created before contribution tracking."""
    edge_stmt = (
        select(AssetEdge)
        .where(col(AssetEdge.upstream_kind) == AssetKind.DOCUMENT.value)
        .where(col(AssetEdge.upstream_id) == document_id)
        .where(col(AssetEdge.downstream_kind) == AssetKind.ENTITY.value)
    )
    if tenant_id is None:
        edge_stmt = edge_stmt.where(col(AssetEdge.tenant_id).is_(None))
    else:
        edge_stmt = edge_stmt.where(col(AssetEdge.tenant_id) == tenant_id)
    edges = list(session.scalars(edge_stmt).all())

    archived = 0
    cleaned = 0
    doc_ref = str(document_id)
    edge_orphaned_entity_ids: list[uuid.UUID] = []
    supported = _supported_without_document(
        session,
        project_id=project_id,
        document_id=document_id,
        entity_ids=[edge.downstream_id for edge in edges],
    )
    for edge in edges:
        entity = session.get(Entity, edge.downstream_id)
        if entity is None or entity.project_id != project_id:
            continue
        if doc_ref in (entity.source_documents or []):
            entity.source_documents = [d for d in (entity.source_documents or []) if d != doc_ref]
            entity.mention_count = max(0, (entity.mention_count or 0) - 1)
            if not entity.source_documents and entity.id not in supported:
                _archive_unsourced(entity)
                archived += 1
                edge_orphaned_entity_ids.append(entity.id)
            session.add(entity)
            cleaned += 1
        session.delete(edge)
    for survivor in _survivors_left_without_sources(
        session,
        project_id=project_id,
        document_id=document_id,
        member_ids=[edge.downstream_id for edge in edges],
    ):
        _archive_unsourced(survivor)
        archived += 1
        edge_orphaned_entity_ids.append(survivor.id)
        session.add(survivor)
    supersede_open_decisions_for_inactivated_entities(
        session,
        entity_ids=edge_orphaned_entity_ids,
        note="superseded because the entity lost its last source document",
    )
    session.flush()
    tombstone_archived_with_inbound_links(
        session, project_id, edge_orphaned_entity_ids, reason=SOURCE_DOCUMENT_REMOVED_REASON
    )

    return {
        "entities_cleaned": cleaned,
        "relationships_deleted": 0,
        "entities_archived": archived,
        "source_contributions_deleted": 0,
        "legacy": 1,
    }


def _delete_document_source_entity_contributions(
    session: Session,
    *,
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> int:
    stmt = (
        delete(OntologyEntityContribution)
        .where(col(OntologyEntityContribution.project_id) == project_id)
        .where(col(OntologyEntityContribution.source_asset_kind) == AssetKind.DOCUMENT.value)
        .where(col(OntologyEntityContribution.source_asset_id) == document_id)
    )
    if tenant_id is None:
        stmt = stmt.where(col(OntologyEntityContribution.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(OntologyEntityContribution.tenant_id) == tenant_id)
    result = session.execute(stmt)
    return int(getattr(result, "rowcount", 0) or 0)


__all__ = [
    "cleanup_document_entity_contributions",
    "record_entity_document_contribution",
    "record_relationship_document_contribution",
]
