from __future__ import annotations

from sqlmodel import Session

from backend.models.documents.documents import Document, DocumentChunk
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.document_projectors.relationship import (
    document_relationship_projector_id,
    document_relationship_write_scope,
    project_document_declared_relationship,
)
from backend.modules.ontology.projection.contract import start_projection_run


def test_document_relationship_projection_uses_evidence_locator_as_source_locator(
    db_session: Session,
    project: Project,
) -> None:
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Relationship source",
        source_path="/docs/relationship-source.txt",
        mime_type="text/plain",
        processing_status="complete",
    )
    db_session.add(document)
    db_session.flush()
    chunk = DocumentChunk(
        document_id=document.id,
        chunk_index=0,
        content="Alpha Institute collaborates with Beta Institute.",
        token_count=6,
    )
    db_session.add(chunk)
    from_entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="institution",
        canonical_name="Alpha Institute",
        aliases=["Alpha Institute"],
        properties={},
    )
    to_entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="institution",
        canonical_name="Beta Institute",
        aliases=["Beta Institute"],
        properties={},
    )
    db_session.add_all([from_entity, to_entity])
    db_session.flush()
    _run, envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=document.id,
        trigger_kind="test",
        projector_id=document_relationship_projector_id(document.id),
        write_scope=document_relationship_write_scope(document.id),
    )
    locator = {"chunk_id": str(chunk.id)}

    projected = project_document_declared_relationship(
        db_session,
        project_id=project.id,
        from_entity_id=from_entity.id,
        to_entity_id=to_entity.id,
        relationship_type="collaborates_with",
        evidence_locator=locator,
        evidence_summary=chunk.content,
        projection_envelope=envelope,
    )

    assert projected.relationship.source_locator == locator
    assert projected.contribution.source_locator == locator
    assert projected.contribution.evidence_locator == locator
    assert projected.contribution.source_asset_id == document.id
