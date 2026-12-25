from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.models.documents.documents import Document, DocumentChunk
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.e2e_scale.unstructured import (
    unstructured_scope_failures,
    unstructured_scope_validation,
)
from backend.modules.ontology.projection.contract import start_projection_run
from backend.modules.ontology.source_entities.contributions import (
    project_source_entity_contribution,
    upsert_source_entity_contribution,
)


def test_unstructured_scope_flags_document_entity_attribution_source_mismatch(
    db_session: Session,
    project: Project,
) -> None:
    document = _document(db_session, project)
    chunk = DocumentChunk(
        document_id=document.id,
        chunk_index=0,
        content="Aligned Institute appears in this page.",
        token_count=6,
    )
    document.chunk_count = 1
    db_session.add(chunk)
    db_session.flush()
    _run, envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=document.id,
        trigger_kind="test",
        projector_id=f"document_entity_projector:{document.id}",
        write_scope=f"document_entity_projector:document:{document.id}",
    )
    contribution = upsert_source_entity_contribution(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        contribution_key="doc:attribution-source",
        extractor_id="document_entity_projector",
        entity_type="institution",
        entity_name="Aligned Institute",
        entity_properties={},
        evidence_text=chunk.content,
        evidence_locator={"chunk_id": str(chunk.id)},
        projection_envelope=envelope,
    )
    entity = project_source_entity_contribution(
        db_session,
        contribution=contribution,
        source_document_id=document.id,
        projection_envelope=envelope,
    ).entity
    db_session.flush()

    validation = unstructured_scope_validation(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        sample_size=5,
    )

    assert validation["document_entity_contributions"] == 1
    assert validation["canonical_entities"] == 1
    assert validation["document_entity_attribution_source_mismatches"] == 0

    contribution.source_locator = {"chunk_id": str(uuid.uuid4())}
    db_session.add(contribution)
    db_session.flush()

    validation = unstructured_scope_validation(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        sample_size=5,
    )

    assert entity.id == contribution.canonical_entity_id
    assert validation["document_entity_attribution_source_mismatches"] == 1
    assert (
        "document projection has 1 document entity attribution source mismatch(s)"
        in unstructured_scope_failures(validation)
    )


def _document(session: Session, project: Project) -> Document:
    document = Document(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Attribution source",
        source_path="/docs/attribution-source.txt",
        mime_type="text/plain",
        processing_status="complete",
    )
    session.add(document)
    session.flush()
    return document
