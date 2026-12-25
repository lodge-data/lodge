from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, col, select

from backend.models.documents.documents import Document, DocumentChunk
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import start_projection_run
from backend.modules.ontology.source_entities.contributions import (
    project_source_entity_contribution,
    upsert_source_entity_contribution,
)
from backend.modules.ontology.source_entities.reuse import (
    document_projection_duplicate_blocks,
)

pytestmark = pytest.mark.unit


def test_document_projection_reuses_same_document_non_person_when_force_creating(
    db_session: Session,
    project: Project,
) -> None:
    document = _document(db_session, project)
    first_chunk = _chunk(db_session, document)
    second_chunk = _chunk(db_session, document, index=1)
    _run, envelope = _projection_run(db_session, project, document)
    first = _contribution(
        db_session,
        project,
        envelope=envelope,
        chunk=first_chunk,
        key="doc:florida-college:first",
        entity_type="institution",
        name="Florida College",
        evidence="Florida College was mentioned.",
    )
    second = _contribution(
        db_session,
        project,
        envelope=envelope,
        chunk=second_chunk,
        key="doc:florida-college:second",
        entity_type="institution",
        name=" florida college ",
        evidence="A later paragraph mentions Florida College again.",
    )

    first_outcome = project_source_entity_contribution(
        db_session,
        contribution=first,
        force_create=True,
        source_document_id=document.id,
        projection_envelope=envelope,
    )
    second_outcome = project_source_entity_contribution(
        db_session,
        contribution=second,
        force_create=True,
        source_document_id=document.id,
        projection_envelope=envelope,
    )

    assert first_outcome.created is True
    assert second_outcome.merged is True
    assert second_outcome.entity.id == first_outcome.entity.id
    assert first.canonical_entity_id == first_outcome.entity.id
    assert second.canonical_entity_id == first_outcome.entity.id
    active_institutions = db_session.exec(
        select(Entity).where(
            col(Entity.project_id) == project.id,
            col(Entity.entity_type) == "institution",
            col(Entity.archived_at).is_(None),
        )
    ).all()
    assert [row.id for row in active_institutions] == [first_outcome.entity.id]


def test_document_projection_does_not_reuse_same_document_person_like_names(
    db_session: Session,
    project: Project,
) -> None:
    document = _document(db_session, project)
    first_chunk = _chunk(db_session, document)
    second_chunk = _chunk(db_session, document, index=1)
    _run, envelope = _projection_run(db_session, project, document)
    first = _contribution(
        db_session,
        project,
        envelope=envelope,
        chunk=first_chunk,
        key="doc:alex-kim:first",
        entity_type="person",
        name="Alex Kim",
        evidence="Alex Kim was mentioned.",
    )
    second = _contribution(
        db_session,
        project,
        envelope=envelope,
        chunk=second_chunk,
        key="doc:alex-kim:second",
        entity_type="person",
        name="Alex Kim",
        evidence="Another Alex Kim appears in a later paragraph.",
    )

    first_outcome = project_source_entity_contribution(
        db_session,
        contribution=first,
        force_create=True,
        source_document_id=document.id,
        projection_envelope=envelope,
    )
    second_outcome = project_source_entity_contribution(
        db_session,
        contribution=second,
        force_create=True,
        source_document_id=document.id,
        projection_envelope=envelope,
    )

    assert first_outcome.created is True
    assert second_outcome.created is True
    assert second_outcome.entity.id != first_outcome.entity.id


def test_document_projection_reuse_is_source_document_scoped(
    db_session: Session,
    project: Project,
) -> None:
    first_document = _document(db_session, project)
    second_document = _document(db_session, project, title="Second document")
    first_chunk = _chunk(db_session, first_document)
    second_chunk = _chunk(db_session, second_document)
    _first_run, first_envelope = _projection_run(db_session, project, first_document)
    _second_run, second_envelope = _projection_run(db_session, project, second_document)
    first = _contribution(
        db_session,
        project,
        envelope=first_envelope,
        chunk=first_chunk,
        key="doc:shared:first",
        entity_type="institution",
        name="Shared Institute",
        evidence="Shared Institute appears in one document.",
    )
    second = _contribution(
        db_session,
        project,
        envelope=second_envelope,
        chunk=second_chunk,
        key="doc:shared:second",
        entity_type="institution",
        name="Shared Institute",
        evidence="Shared Institute appears in another document.",
    )

    first_outcome = project_source_entity_contribution(
        db_session,
        contribution=first,
        force_create=True,
        source_document_id=first_document.id,
        projection_envelope=first_envelope,
    )
    second_outcome = project_source_entity_contribution(
        db_session,
        contribution=second,
        force_create=True,
        source_document_id=second_document.id,
        projection_envelope=second_envelope,
    )

    assert first_outcome.created is True
    assert second_outcome.created is True
    assert second_outcome.entity.id != first_outcome.entity.id


def test_document_projection_reuses_same_document_non_person_without_caller_flag(
    db_session: Session,
    project: Project,
) -> None:
    document = _document(db_session, project)
    first_chunk = _chunk(db_session, document)
    second_chunk = _chunk(db_session, document, index=1)
    _run, envelope = _projection_run(db_session, project, document)
    first = _contribution(
        db_session,
        project,
        envelope=envelope,
        chunk=first_chunk,
        key="doc:source-scoped:first",
        entity_type="institution",
        name="Florida College",
        evidence="Florida College was mentioned.",
    )
    second = _contribution(
        db_session,
        project,
        envelope=envelope,
        chunk=second_chunk,
        key="doc:source-scoped:second",
        entity_type="institution",
        name="florida college",
        evidence="Another mention in the same document.",
    )

    first_outcome = project_source_entity_contribution(
        db_session,
        contribution=first,
        source_document_id=document.id,
        projection_envelope=envelope,
    )
    second_outcome = project_source_entity_contribution(
        db_session,
        contribution=second,
        source_document_id=document.id,
        projection_envelope=envelope,
    )

    assert first_outcome.created is True
    assert second_outcome.merged is True
    assert second_outcome.entity.id == first_outcome.entity.id


def test_document_projection_does_not_cross_document_same_name_merge_without_hard_id(
    db_session: Session,
    project: Project,
) -> None:
    first_document = _document(db_session, project)
    second_document = _document(db_session, project, title="Second document")
    first_chunk = _chunk(db_session, first_document)
    second_chunk = _chunk(db_session, second_document)
    _first_run, first_envelope = _projection_run(db_session, project, first_document)
    _second_run, second_envelope = _projection_run(db_session, project, second_document)
    first = _contribution(
        db_session,
        project,
        envelope=first_envelope,
        chunk=first_chunk,
        key="doc:global-name:first",
        entity_type="institution",
        name="Shared Institute",
        evidence="Shared Institute appears in one document.",
    )
    second = _contribution(
        db_session,
        project,
        envelope=second_envelope,
        chunk=second_chunk,
        key="doc:global-name:second",
        entity_type="institution",
        name="Shared Institute",
        evidence="Shared Institute appears in another document.",
    )

    first_outcome = project_source_entity_contribution(
        db_session,
        contribution=first,
        source_document_id=first_document.id,
        projection_envelope=first_envelope,
    )
    second_outcome = project_source_entity_contribution(
        db_session,
        contribution=second,
        source_document_id=second_document.id,
        projection_envelope=second_envelope,
    )

    assert first_outcome.created is True
    assert second_outcome.created is True
    assert second_outcome.entity.id != first_outcome.entity.id


def test_document_projection_rejects_explicit_cross_document_merge_without_hard_id(
    db_session: Session,
    project: Project,
) -> None:
    first_document = _document(db_session, project)
    second_document = _document(db_session, project, title="Second document")
    first_chunk = _chunk(db_session, first_document)
    second_chunk = _chunk(db_session, second_document)
    _first_run, first_envelope = _projection_run(db_session, project, first_document)
    _second_run, second_envelope = _projection_run(db_session, project, second_document)
    first = _contribution(
        db_session,
        project,
        envelope=first_envelope,
        chunk=first_chunk,
        key="doc:explicit:first",
        entity_type="institution",
        name="Shared Institute",
        evidence="Shared Institute appears in one document.",
    )
    second = _contribution(
        db_session,
        project,
        envelope=second_envelope,
        chunk=second_chunk,
        key="doc:explicit:second",
        entity_type="institution",
        name="Shared Institute",
        evidence="Shared Institute appears in another document.",
    )
    first_outcome = project_source_entity_contribution(
        db_session,
        contribution=first,
        source_document_id=first_document.id,
        projection_envelope=first_envelope,
    )

    with pytest.raises(ValueError, match="cannot merge across source documents"):
        project_source_entity_contribution(
            db_session,
            contribution=second,
            merge_with_entity_id=first_outcome.entity.id,
            source_document_id=second_document.id,
            projection_envelope=second_envelope,
        )


def test_document_projection_duplicate_blocks_find_source_scoped_non_person_block(
    db_session: Session,
    project: Project,
) -> None:
    document = _document(db_session, project)
    keeper = _document_sourced_entity(
        project,
        document_id=document.id,
        entity_type="institution",
        name="Florida College",
    )
    victim = _document_sourced_entity(
        project,
        document_id=document.id,
        entity_type="institution",
        name=" florida college ",
    )
    person_a = _document_sourced_entity(
        project,
        document_id=document.id,
        entity_type="person",
        name="Alex Kim",
    )
    person_b = _document_sourced_entity(
        project,
        document_id=document.id,
        entity_type="person",
        name="Alex Kim",
    )
    db_session.add_all([keeper, victim, person_a, person_b])
    db_session.flush()
    victim_id = victim.id
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=GRAPH_REVISION_ACTIVE,
        source_kind="test",
        metadata_json={"membership_mode": "canonical_overrides", "membership_count": 5},
    )
    db_session.add(revision)
    db_session.flush()
    membership = EntityGraphRevisionMembership(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_id=revision.id,
        canonical_entity_id=keeper.id,
        member_entity_id=victim.id,
        membership_status="merged",
        entity_snapshot={"canonical_name": victim.canonical_name},
    )
    db_session.add(membership)
    db_session.flush()

    blocks = document_projection_duplicate_blocks(db_session, project=project)

    assert [(block.entity_type, block.normalized_name) for block in blocks] == [
        ("institution", "florida college")
    ]
    assert set(blocks[0].entity_ids) == {keeper.id, victim_id}


def _projection_run(session: Session, project: Project, document: Document):
    return start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=document.id,
        trigger_kind="test",
        projector_id=f"document_entity_projector:{document.id}",
        write_scope=f"document_entity_projector:document:{document.id}",
    )


def _contribution(
    session: Session,
    project: Project,
    *,
    envelope,
    chunk: DocumentChunk,
    key: str,
    entity_type: str,
    name: str,
    evidence: str,
):
    return upsert_source_entity_contribution(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        contribution_key=key,
        extractor_id="document_entity_projector",
        entity_type=entity_type,
        entity_name=name,
        entity_properties={},
        evidence_text=evidence,
        evidence_locator={"chunk_id": str(chunk.id)},
        projection_envelope=envelope,
    )


def _document(
    session: Session,
    project: Project,
    *,
    title: str = "Author list",
) -> Document:
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title=title,
        source_path="/docs/author-list.txt",
        mime_type="text/plain",
        processing_status="complete",
    )
    session.add(document)
    session.flush()
    return document


def _chunk(session: Session, document: Document, *, index: int = 0) -> DocumentChunk:
    chunk = DocumentChunk(
        document_id=document.id,
        chunk_index=index,
        content="Authors: Oskar Schill",
        token_count=3,
    )
    session.add(chunk)
    session.flush()
    return chunk


def _document_sourced_entity(
    project: Project,
    *,
    document_id: uuid.UUID,
    entity_type: str,
    name: str,
) -> Entity:
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        aliases=[name],
        properties={},
        mention_count=1,
        source_documents=[str(document_id)],
        context_summary="",
        source_asset_kind=AssetKind.DOCUMENT.value,
        source_asset_id=document_id,
        projector_id=f"document_entity_projector:{document_id}",
        write_scope=f"document_entity_projector:document:{document_id}",
    )
