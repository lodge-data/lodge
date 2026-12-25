"""Network graph projection signature tests."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

import backend.core.network.projections as projection_cache
from backend.models.documents.documents import Document
from backend.models.knowledge.entity_document_contributions import EntityDocumentContribution
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_REVIEW,
    EntityResolutionCandidate,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.tests.unit.network.network_graph_projection_helpers import _seed_graph

pytestmark = pytest.mark.unit


def test_network_graph_signature_ignores_resolution_candidate_samples(
    db_session: Session,
    project: Project,
) -> None:
    source, target, _relationship = _seed_graph(db_session, project)
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        version=1,
        strategy="probabilistic_auto",
    )
    db_session.add(contract)
    db_session.flush()
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=contract.entity_type_name,
        status="completed",
        engine="splink_duckdb",
        counts={"stored_candidate_count": 0},
    )
    db_session.add(run)
    db_session.commit()

    before = projection_cache.network_graph_signature(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.add(
        EntityResolutionCandidate(
            tenant_id=project.tenant_id,
            project_id=project.id,
            run_id=run.id,
            contract_id=contract.id,
            contract_version=contract.version,
            entity_type_name=contract.entity_type_name,
            pair_key=f"{source.id}:{target.id}",
            source_entity_id=source.id,
            candidate_entity_id=target.id,
            source_kind="splink_sample",
            score=0.51,
            action=RESOLUTION_CANDIDATE_REVIEW,
            explanation="bounded QA sample only",
            evidence={"sample": True},
        )
    )
    db_session.commit()

    after = projection_cache.network_graph_signature(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )

    assert after == before


def test_network_graph_signature_ignores_inactive_resolution_runs(
    db_session: Session,
    project: Project,
) -> None:
    _source, _target, _relationship = _seed_graph(db_session, project)
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        version=1,
        strategy="probabilistic_auto",
    )
    db_session.add(contract)
    db_session.commit()

    before = projection_cache.network_graph_signature(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.add(
        EntityResolutionRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            contract_id=contract.id,
            contract_version=contract.version,
            entity_type_name=contract.entity_type_name,
            status="completed",
            engine="splink_duckdb",
            counts={
                "auto_merge": 10,
                "review_sample": 5,
                "created_inactive_revision": True,
            },
            metadata_json={"graph_effect": "inactive_revision_only"},
        )
    )
    db_session.commit()

    after = projection_cache.network_graph_signature(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )

    assert after == before


def test_network_graph_signature_ignores_cross_tenant_resolution_contracts(
    db_session: Session,
    project: Project,
) -> None:
    _source, _target, _relationship = _seed_graph(db_session, project)

    before = projection_cache.network_graph_signature(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.add(
        EntityResolutionContract(
            tenant_id=uuid.uuid4(),
            project_id=project.id,
            entity_type_name="person",
            version=1,
            enabled=True,
            strategy="deterministic_only",
        )
    )
    db_session.commit()

    after = projection_cache.network_graph_signature(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )

    assert after == before


def test_network_graph_signature_tracks_source_entity_contributions(
    db_session: Session,
    project: Project,
) -> None:
    source, _target, _relationship = _seed_graph(db_session, project)

    before = projection_cache.network_graph_signature(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.add(
        OntologyEntityContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind=AssetKind.DOCUMENT.value,
            source_asset_id=uuid.uuid4(),
            contribution_key="document:ada",
            extractor_id="document_entity_projector",
            entity_type=source.entity_type,
            entity_name=source.canonical_name,
            entity_properties={},
            canonical_entity_id=source.id,
            status="projected",
        )
    )
    db_session.commit()

    after = projection_cache.network_graph_signature(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )

    assert after != before


def test_network_graph_signature_tracks_document_entity_attribution(
    db_session: Session,
    project: Project,
) -> None:
    source, _target, _relationship = _seed_graph(db_session, project)

    before = projection_cache.network_graph_signature(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Ada document",
        source_path="/docs/ada.txt",
        mime_type="text/plain",
        processing_status="complete",
    )
    db_session.add(document)
    db_session.flush()
    db_session.add(
        EntityDocumentContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            document_id=document.id,
            entity_id=source.id,
            mention_count=1,
            source_asset_kind=AssetKind.DOCUMENT.value,
            source_asset_id=document.id,
            source_locator={"chunk_id": str(uuid.uuid4())},
            projector_id="document_entity_projector:test",
            write_scope="document_entity_projector:document:test",
        )
    )
    db_session.commit()

    after = projection_cache.network_graph_signature(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )

    assert after != before
