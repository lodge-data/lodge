"""Unit coverage for ontology property provenance helpers."""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlmodel import Session, col, select

from backend.core.ontology.pipeline.chunks import process_chunk_entities
from backend.core.ontology.provenance.properties import (
    record_entity_property_provenance,
    summarize_entity_property_provenance,
)
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.document_projectors.entity import DOCUMENT_ENTITY_PROJECTOR_KEY
from backend.modules.ontology.entity_profiles.service import (
    materialize_entity_profile,
)
from backend.modules.ontology.entity_profiles.sources import combined_profile_sources
from backend.modules.ontology.entity_survivors import survivor_ids
from backend.modules.ontology.projection.contract import ProjectionEnvelope, start_projection_run
from backend.modules.ontology.read_model_components import active_component_entity_ids
from backend.modules.ontology.resolution.manual_merge_batch import merge_entity_batch
from backend.tests.support.database_roles import system_scope

pytestmark = pytest.mark.unit


def _projection_envelope(session: Session, project: Project) -> ProjectionEnvelope:
    _run, envelope = start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=uuid.uuid4(),
        trigger_kind="test",
        projector_id="test_projector",
        write_scope=f"test:{project.id}",
    )
    return envelope


def test_document_extraction_records_property_provenance(
    db_session: Session,
    session_factory,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="account",
            display_name="Account",
            properties=[{"name": "risk_score", "type": "number"}],
        )
    )
    doc = Document(
        title="Acme Brief",
        source_path="/docs/acme.txt",
        mime_type="text/plain",
        project_id=project.id,
        processing_status="complete",
    )
    db_session.add(doc)
    db_session.flush()
    chunk = DocumentChunk(
        document_id=doc.id,
        chunk_index=0,
        content="Acme has risk score 83.",
        token_count=6,
    )
    db_session.add(chunk)
    db_session.commit()

    async def fake_extract(**kwargs):
        return {
            "entities": [
                {
                    "name": "Acme",
                    "type": "account",
                    "properties": {"risk_score": 83},
                    "context": "Acme has risk score 83.",
                }
            ],
            "relationships": [],
        }

    async def fake_find_candidates(*args, **kwargs):
        return []

    async def fake_resolve_entity(*args, **kwargs):
        return None

    monkeypatch.setattr(
        "backend.core.ontology.pipeline.chunks.extract_entities_from_chunk",
        fake_extract,
    )
    monkeypatch.setattr(
        "backend.core.ontology.pipeline.chunks.find_candidates",
        fake_find_candidates,
    )
    monkeypatch.setattr("backend.core.ontology.pipeline.chunks.resolve_entity", fake_resolve_entity)

    result = asyncio.run(
        process_chunk_entities(
            client=object(),
            model="test-model",
            session_factory=session_factory,
            project_id=project.id,
            chunk_text=chunk.content,
            document_id=str(doc.id),
            document_title=doc.title,
            chunk_id=chunk.id,
        )
    )

    assert result == {"entities_created": 1, "entities_merged": 0, "relationships": 0}
    entity = db_session.scalar(select(Entity).where(col(Entity.canonical_name) == "Acme"))
    assert entity is not None
    rows = list(
        db_session.scalars(
            select(OntologyPropertyProvenance).where(
                col(OntologyPropertyProvenance.entity_id) == entity.id
            )
        ).all()
    )
    assert {row.property_name for row in rows} == {"canonical_name", "risk_score"}
    risk = next(row for row in rows if row.property_name == "risk_score")
    assert risk.source_kind == "document"
    assert risk.document_id == doc.id
    assert risk.document_chunk_id == chunk.id
    assert risk.source_locator == {"chunk_id": str(chunk.id)}
    assert risk.output_locator == {"property": "risk_score"}
    assert risk.projection_run_id is not None
    assert risk.projector_id == f"{DOCUMENT_ENTITY_PROJECTOR_KEY}:{doc.id}"
    contribution = db_session.scalar(
        select(OntologyEntityContribution).where(
            col(OntologyEntityContribution.canonical_entity_id) == entity.id
        )
    )
    assert contribution is not None
    assert contribution.source_asset_kind == "document"
    assert contribution.source_asset_id == doc.id
    assert contribution.evidence_locator == {"chunk_id": str(chunk.id)}
    assert contribution.status == "projected"


def test_merge_preserves_distinct_property_provenance_records(
    db_session: Session,
    project: Project,
) -> None:
    keeper = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="account",
        canonical_name="Acme",
        aliases=["Acme"],
        properties={"risk_score": 83},
        mention_count=1,
    )
    victim = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="account",
        canonical_name="ACME Corp",
        aliases=["ACME Corp"],
        properties={"risk_score": 91},
        mention_count=1,
    )
    db_session.add_all([keeper, victim])
    db_session.flush()
    record_entity_property_provenance(
        db_session,
        project_id=project.id,
        entity_id=keeper.id,
        property_name="risk_score",
        value=83,
        source_kind=AssetKind.DATATABLE,
        source_id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        projection_envelope=_projection_envelope(db_session, project),
    )
    record_entity_property_provenance(
        db_session,
        project_id=project.id,
        entity_id=victim.id,
        property_name="risk_score",
        value=91,
        source_kind=AssetKind.DATATABLE,
        source_id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        projection_envelope=_projection_envelope(db_session, project),
    )
    db_session.flush()

    keeper_id, victim_id = keeper.id, victim.id
    with system_scope(db_session):
        merge_entity_batch(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            keeper_entity_id=keeper_id,
            duplicate_entity_ids=[victim_id],
            actor_id=None,
            canonical_name=None,
            note="same account",
        )
    db_session.commit()
    db_session.expire_all()
    keeper = db_session.get(Entity, keeper_id)
    assert keeper is not None
    db_session.commit()

    # Each record stays on the entity whose source made the claim; the merge
    # moves nothing, and readers of the keeper see both through membership.
    assert survivor_ids(db_session, project_id=project.id, entity_ids=[victim_id]) == {
        victim_id: keeper_id
    }
    stored = {
        row.entity_id
        for row in db_session.scalars(
            select(OntologyPropertyProvenance).where(
                col(OntologyPropertyProvenance.entity_id).in_([keeper_id, victim_id])
            )
        ).all()
    }
    assert stored == {keeper_id, victim_id}
    # The entity read materializes the keeper from its whole component, so the
    # profile summary counts both claims and flags the disagreement.
    component = active_component_entity_ids(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=None,
        entity_id=keeper_id,
    )
    assert {keeper_id, victim_id} <= set(component)
    materialize_entity_profile(
        db_session,
        keeper,
        generate_llm_summary=False,
        sources=combined_profile_sources(db_session, component),
    )
    db_session.commit()
    summary = summarize_entity_property_provenance(
        db_session,
        entity_id=keeper.id,
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=None,
    )
    assert summary["risk_score"]["evidence_count"] == 2
    assert summary["risk_score"]["has_conflict"] is True
