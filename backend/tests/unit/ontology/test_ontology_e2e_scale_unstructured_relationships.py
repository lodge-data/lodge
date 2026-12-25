from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlmodel import Session, select

from backend.models.assets.graph_executions import (
    AssetGraphExecution,
    AssetGraphExecutionStatus,
)
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.projects.projects import Project
from backend.modules.asset_graph.dispatch.status import execution_dedupe_key
from backend.modules.assets import AssetKind
from backend.modules.ontology.document_projectors.relationship import (
    document_relationship_projector_id,
    document_relationship_write_scope,
    project_document_declared_relationship,
)
from backend.modules.ontology.e2e_scale.unstructured import (
    unstructured_scope_failures,
    unstructured_scope_validation,
)
from backend.modules.ontology.projection.contract import start_projection_run
from backend.modules.ontology.source_entities.contributions import (
    project_source_entity_contribution,
    upsert_source_entity_contribution,
)


def test_unstructured_scope_covers_document_declared_relationship_projector(
    db_session: Session,
    project: Project,
) -> None:
    document = _document(db_session, project, title="Relationship source")
    from_entity = _project_document_entity(
        db_session,
        project,
        document=document,
        contribution_key="doc:alpha",
        name="Alpha Institute",
    )
    to_entity = _project_document_entity(
        db_session,
        project,
        document=document,
        contribution_key="doc:beta",
        name="Beta Institute",
    )
    chunk = _first_chunk(db_session, document)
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
    project_document_declared_relationship(
        db_session,
        project_id=project.id,
        from_entity_id=from_entity.id,
        to_entity_id=to_entity.id,
        relationship_type="collaborates_with",
        evidence_locator={"chunk_id": str(chunk.id)},
        evidence_summary=chunk.content,
        projection_envelope=envelope,
    )
    _execution(db_session, project, document, status=AssetGraphExecutionStatus.SUCCEEDED)
    db_session.flush()

    validation = unstructured_scope_validation(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        sample_size=5,
    )

    assert validation["document_relationships"] == 1
    assert validation["document_relationship_contributions"] == 1
    assert validation["document_relationship_missing_or_archived_endpoints"] == 0
    assert validation["document_relationship_endpoint_source_document_mismatches"] == 0
    assert unstructured_scope_failures(validation) == []


def test_unstructured_scope_flags_real_document_relationship_without_chunk(
    db_session: Session,
    project: Project,
) -> None:
    document = _document(db_session, project, title="Broken relationship source")
    from_entity = _project_document_entity(
        db_session,
        project,
        document=document,
        contribution_key="doc:broken-alpha",
        name="Alpha Institute",
    )
    to_entity = _project_document_entity(
        db_session,
        project,
        document=document,
        contribution_key="doc:broken-beta",
        name="Beta Institute",
    )
    db_session.add(
        OntologyRelationshipContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind=AssetKind.DOCUMENT.value,
            source_asset_id=document.id,
            source_locator={"chunk_id": str(uuid.uuid4())},
            contribution_key="broken-doc-relationship",
            relationship_type="collaborates_with",
            relationship_properties={},
            evidence_locator={"chunk_id": str(uuid.uuid4())},
            evidence_summary="Broken relationship evidence.",
            from_entity_id=from_entity.id,
            to_entity_id=to_entity.id,
            relationship_id=uuid.uuid4(),
            status="active",
            projector_id=document_relationship_projector_id(document.id),
            write_scope=document_relationship_write_scope(document.id),
        )
    )
    _execution(db_session, project, document, status=AssetGraphExecutionStatus.SUCCEEDED)
    db_session.flush()

    validation = unstructured_scope_validation(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        sample_size=5,
    )

    failures = unstructured_scope_failures(validation)
    assert validation["document_relationship_missing_relationships"] == 1
    assert validation["document_relationship_missing_evidence_chunks"] == 1
    assert (
        "document projection has 1 document relationship contribution pointing at missing edge(s)"
        in failures
    )
    assert (
        "document projection has 1 document relationship contribution missing evidence chunk(s)"
        in failures
    )


class _DocumentContribution:
    def __init__(self, contribution, envelope) -> None:
        self.contribution = contribution
        self.envelope = envelope


def _project_document_entity(
    session: Session,
    project: Project,
    *,
    document: Document,
    contribution_key: str,
    name: str,
):
    document_contribution = _document_contribution(
        session,
        project,
        document=document,
        contribution_key=contribution_key,
        name=name,
    )
    return project_source_entity_contribution(
        session,
        contribution=document_contribution.contribution,
        source_document_id=document.id,
        projection_envelope=document_contribution.envelope,
    ).entity


def _document_contribution(
    session: Session,
    project: Project,
    *,
    document: Document,
    contribution_key: str,
    name: str,
) -> _DocumentContribution:
    chunk = DocumentChunk(
        document_id=document.id,
        chunk_index=0,
        content=f"{name} appears in this page.",
        token_count=6,
    )
    document.chunk_count = max(document.chunk_count, 1)
    session.add(document)
    session.add(chunk)
    session.flush()
    _run, envelope = start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=document.id,
        trigger_kind="test",
        projector_id=f"document_entity_projector:{document.id}",
        write_scope=f"document_entity_projector:document:{document.id}",
    )
    contribution = upsert_source_entity_contribution(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        contribution_key=contribution_key,
        extractor_id="document_entity_projector",
        entity_type="institution",
        entity_name=name,
        entity_properties={},
        evidence_text=chunk.content,
        evidence_locator={"chunk_id": str(chunk.id)},
        projection_envelope=envelope,
    )
    return _DocumentContribution(contribution, envelope)


def _first_chunk(session: Session, document: Document) -> DocumentChunk:
    chunk = session.exec(
        select(DocumentChunk).where(DocumentChunk.document_id == document.id).limit(1)
    ).one_or_none()
    if chunk is None:
        raise AssertionError("document entity projection test did not create a chunk")
    return chunk


def _document(session: Session, project: Project, *, title: str) -> Document:
    document = Document(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        title=title,
        source_path=f"/docs/{title.lower().replace(' ', '-')}.txt",
        mime_type="text/plain",
        processing_status="complete",
    )
    session.add(document)
    session.flush()
    return document


def _execution(
    session: Session,
    project: Project,
    document: Document,
    *,
    status: str,
) -> AssetGraphExecution:
    now = datetime.now(timezone.utc)
    row = AssetGraphExecution(
        tenant_id=project.tenant_id,
        asset_key="entities",
        partition_key=str(document.id),
        dedupe_key=execution_dedupe_key("entities", str(document.id), project.tenant_id),
        status=status,
        attempts=1,
        source="test",
        last_started_at=now - timedelta(minutes=1),
        last_finished_at=now,
        next_attempt_at=now,
    )
    session.add(row)
    return row
