from __future__ import annotations

import pytest
from sqlmodel import Session, col, select

from backend.models.documents.documents import Document, DocumentChunk
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.identity_resolution.contracts import seed_identity_namespaces
from backend.modules.ontology.projection.contract import start_projection_run
from backend.modules.ontology.source_entities.contributions import (
    project_source_entity_contribution,
    upsert_source_entity_contribution,
)

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("acting_admin")]


def test_source_projection_does_not_same_name_merge_conflicting_hard_ids(
    db_session: Session,
    project: Project,
) -> None:
    existing = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name="Oskar Schill",
        aliases=["Oskar Schill"],
        properties={"orcid": "https://orcid.org/0000-0003-4968-2367"},
        mention_count=1,
    )
    db_session.add(existing)
    db_session.flush()
    document = _document(db_session, project)
    chunk = _chunk(db_session, document)
    _run, envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=document.id,
        trigger_kind="test",
        projector_id="document_entity_projector:test",
        write_scope="document_entity_projector:test",
    )
    contribution = upsert_source_entity_contribution(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        contribution_key="doc:oskar-schill",
        extractor_id="document_entity_projector",
        entity_type="author",
        entity_name="Oskar Schill",
        entity_properties={"orcid": "https://orcid.org/0000-0003-1713-2766"},
        evidence_text="Authors: Oskar Schill",
        evidence_locator={"chunk_id": str(chunk.id)},
        projection_envelope=envelope,
    )
    namespace = {row.name: row for row in seed_identity_namespaces(db_session, tenant_id=None)}[
        "orcid"
    ]
    db_session.add(
        EntityIdentifierClaim(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=existing.id,
            entity_type_name="author",
            namespace_id=namespace.id,
            namespace_name="orcid",
            raw_value="https://orcid.org/0000-0003-1713-2766",
            normalized_value="0000-0003-1713-2766",
            ontology_entity_contribution_id=contribution.id,
            validation_status="valid",
        )
    )
    db_session.flush()

    outcome = project_source_entity_contribution(
        db_session,
        contribution=contribution,
        source_document_id=envelope.source.asset_id,
        projection_envelope=envelope,
    )

    assert outcome.created is True
    assert outcome.entity.id != existing.id
    assert outcome.entity.canonical_name == existing.canonical_name
    db_session.refresh(existing)
    assert existing.mention_count == 1
    contributions = list(db_session.scalars(select(OntologyEntityContribution)).all())
    assert contributions[0].canonical_entity_id == outcome.entity.id
    assert contributions[0].source_locator == {"chunk_id": str(chunk.id)}
    claim = db_session.scalar(
        select(EntityIdentifierClaim).where(
            col(EntityIdentifierClaim.ontology_entity_contribution_id) == contribution.id
        )
    )
    assert claim is not None
    assert claim.entity_id == outcome.entity.id


def test_source_projection_reuses_same_name_entity_when_hard_ids_match(
    db_session: Session,
    project: Project,
) -> None:
    existing = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name="Oskar Schill",
        aliases=["Oskar Schill"],
        properties={"orcid": "https://orcid.org/0000-0003-4968-2367"},
        mention_count=1,
    )
    db_session.add(existing)
    db_session.flush()
    document = _document(db_session, project)
    chunk = _chunk(db_session, document)
    _run, envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=document.id,
        trigger_kind="test",
        projector_id="document_entity_projector:test",
        write_scope="document_entity_projector:test",
    )
    contribution = upsert_source_entity_contribution(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        contribution_key="doc:oskar-schill",
        extractor_id="document_entity_projector",
        entity_type="author",
        entity_name="Oskar Schill",
        entity_properties={"orcid": "https://orcid.org/0000-0003-4968-2367"},
        evidence_text="Authors: Oskar Schill",
        evidence_locator={"chunk_id": str(chunk.id)},
        projection_envelope=envelope,
    )

    outcome = project_source_entity_contribution(
        db_session,
        contribution=contribution,
        source_document_id=envelope.source.asset_id,
        projection_envelope=envelope,
    )

    assert outcome.merged is True
    assert outcome.entity.id == existing.id
    db_session.refresh(existing)
    assert existing.mention_count == 2
    contribution_row = db_session.scalar(
        select(OntologyEntityContribution).where(
            col(OntologyEntityContribution.canonical_entity_id) == existing.id
        )
    )
    assert contribution_row is not None


def test_source_projection_reuses_same_name_entity_when_claim_row_hard_id_matches(
    db_session: Session,
    project: Project,
) -> None:
    existing = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name="Oskar Schill",
        aliases=["Oskar Schill"],
        properties={"orcid": "https://orcid.org/0000-0003-4968-2367"},
        mention_count=1,
    )
    db_session.add(existing)
    db_session.flush()
    document = _document(db_session, project)
    chunk = _chunk(db_session, document)
    _run, envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=document.id,
        trigger_kind="test",
        projector_id="document_entity_projector:test",
        write_scope="document_entity_projector:test",
    )
    contribution = upsert_source_entity_contribution(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        contribution_key="doc:oskar-schill",
        extractor_id="document_entity_projector",
        entity_type="author",
        entity_name="Oskar Schill",
        entity_properties={},
        evidence_text="Authors: Oskar Schill",
        evidence_locator={"chunk_id": str(chunk.id)},
        projection_envelope=envelope,
    )
    namespace = {row.name: row for row in seed_identity_namespaces(db_session, tenant_id=None)}[
        "orcid"
    ]
    db_session.add(
        EntityIdentifierClaim(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="author",
            namespace_id=namespace.id,
            namespace_name="orcid",
            raw_value="https://orcid.org/0000-0003-4968-2367",
            normalized_value="0000-0003-4968-2367",
            ontology_entity_contribution_id=contribution.id,
            validation_status="valid",
        )
    )
    db_session.flush()

    outcome = project_source_entity_contribution(
        db_session,
        contribution=contribution,
        source_document_id=envelope.source.asset_id,
        projection_envelope=envelope,
    )

    assert outcome.merged is True
    assert outcome.entity.id == existing.id
    claim = db_session.scalar(
        select(EntityIdentifierClaim).where(
            col(EntityIdentifierClaim.ontology_entity_contribution_id) == contribution.id
        )
    )
    assert claim is not None
    assert claim.entity_id == existing.id


def test_source_projection_skips_conflicting_same_name_before_matching_entity(
    db_session: Session,
    project: Project,
) -> None:
    conflicting = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name="Oskar Schill",
        aliases=["Oskar Schill"],
        properties={"orcid": "https://orcid.org/0000-0003-4968-2367"},
        mention_count=1,
    )
    matching = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name="Oskar Schill",
        aliases=["Oskar Schill"],
        properties={"orcid": "https://orcid.org/0000-0003-1713-2766"},
        mention_count=1,
    )
    db_session.add_all([conflicting, matching])
    db_session.flush()
    document = _document(db_session, project)
    chunk = _chunk(db_session, document)
    _run, envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=document.id,
        trigger_kind="test",
        projector_id="document_entity_projector:test",
        write_scope="document_entity_projector:test",
    )
    contribution = upsert_source_entity_contribution(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        contribution_key="doc:oskar-schill",
        extractor_id="document_entity_projector",
        entity_type="author",
        entity_name="Oskar Schill",
        entity_properties={"orcid": "https://orcid.org/0000-0003-1713-2766"},
        evidence_text="Authors: Oskar Schill",
        evidence_locator={"chunk_id": str(chunk.id)},
        projection_envelope=envelope,
    )

    outcome = project_source_entity_contribution(
        db_session,
        contribution=contribution,
        source_document_id=envelope.source.asset_id,
        projection_envelope=envelope,
    )

    assert outcome.merged is True
    assert outcome.entity.id == matching.id
    db_session.refresh(conflicting)
    assert conflicting.mention_count == 1


def test_source_projection_reprojects_refreshed_person_contribution_into_own_entity(
    db_session: Session,
    project: Project,
) -> None:
    document = _document(db_session, project)
    chunk = _chunk(db_session, document)
    _run, envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=document.id,
        trigger_kind="test",
        projector_id="document_entity_projector:test",
        write_scope="document_entity_projector:test",
    )
    contribution = upsert_source_entity_contribution(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        contribution_key="doc:zeno-tarrant",
        extractor_id="document_entity_projector",
        entity_type="person",
        entity_name="Zeno Tarrant",
        entity_properties={"position": "QB"},
        evidence_text="Zeno Tarrant on the roster.",
        evidence_locator={"chunk_id": str(chunk.id)},
        projection_envelope=envelope,
    )
    first = project_source_entity_contribution(
        db_session,
        contribution=contribution,
        source_document_id=envelope.source.asset_id,
        projection_envelope=envelope,
    )
    assert first.created is True

    # A second extraction record with the same key but different attributes
    # (a roster listing the same player twice) refreshes the contribution and
    # resets its status, so the projection re-runs with a merge target.
    refreshed = upsert_source_entity_contribution(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        contribution_key="doc:zeno-tarrant",
        extractor_id="document_entity_projector",
        entity_type="person",
        entity_name="Zeno Tarrant",
        entity_properties={"class_year": "JR"},
        evidence_text="Zeno Tarrant on the roster.",
        evidence_locator={"chunk_id": str(chunk.id)},
        projection_envelope=envelope,
    )
    assert refreshed.id == contribution.id
    assert refreshed.status == "extracted"

    outcome = project_source_entity_contribution(
        db_session,
        contribution=refreshed,
        source_document_id=envelope.source.asset_id,
        projection_envelope=envelope,
    )

    assert outcome.entity.id == first.entity.id
    assert outcome.created is False


def test_source_projection_drops_blank_named_property(
    db_session: Session,
    project: Project,
) -> None:
    # A machine-extracted record can carry an empty attribute key. A property
    # with no name cannot carry provenance (the output locator requires a
    # non-empty name) and would otherwise fail the whole document at
    # projection time; it must be dropped at the contribution boundary.
    document = _document(db_session, project)
    chunk = _chunk(db_session, document)
    _run, envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=document.id,
        trigger_kind="test",
        projector_id="document_entity_projector:test",
        write_scope="document_entity_projector:test",
    )
    contribution = upsert_source_entity_contribution(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        contribution_key="doc:blank-prop",
        extractor_id="document_entity_projector",
        entity_type="person",
        entity_name="Garrin Pattlow",
        entity_properties={"": "junk", "  ": "blank", "role": "head coach"},
        evidence_text="Garrin Pattlow coached.",
        evidence_locator={"chunk_id": str(chunk.id)},
        projection_envelope=envelope,
    )
    # Blank-named properties are gone; the real one survives.
    assert contribution.entity_properties == {"role": "head coach"}

    # Projection must not raise on the blank property name.
    outcome = project_source_entity_contribution(
        db_session,
        contribution=contribution,
        source_document_id=envelope.source.asset_id,
        projection_envelope=envelope,
    )
    assert outcome.entity.canonical_name == "Garrin Pattlow"


def _document(session: Session, project: Project) -> Document:
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Author list",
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
