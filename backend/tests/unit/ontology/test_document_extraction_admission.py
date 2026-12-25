"""Document contracts must authorize work before destructive or paid operations."""

from __future__ import annotations

import uuid
from datetime import timedelta
from unittest.mock import Mock

import pytest
from sqlmodel import Session, select

from backend.models.base import utcnow
from backend.models.documents.documents import Document
from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.ontology_projection_policies import OntologyProjectionPolicy
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.projects.projects import Project
from backend.modules.asset_graph.assets.entities import EntitiesError, materialize_entities
from backend.modules.ontology.asset_contracts.blocked import (
    LAST_BLOCKED_AT_KEY,
    REPEAT_COUNT_KEY,
)
from backend.modules.ontology.asset_contracts.document_scope import configuration_errors
from backend.modules.ontology.document_extraction_admission import contract_ready_document_ids
from backend.modules.ontology.extraction_batch.scope import count_batch_scope, resolve_batch_scope
from backend.tests.support.ontology_extraction_contracts import configure_document_extraction
from backend.tests.unit.asset_entities.helpers import make_context


@pytest.mark.parametrize(
    ("metadata", "allowed"),
    [
        ({}, False),
        ({"ontology_contract_mode": "entities_only"}, False),
        ({"ontology_contract_mode": "entities_only", "allowed_entity_types": []}, False),
        ({"ontology_contract_mode": "entities_only", "allowed_entity_types": ["*"]}, False),
        (
            {
                "ontology_contract_mode": "entities_only",
                "entity_type_scope": "selected",
                "allowed_entity_types": [],
            },
            False,
        ),
        ({"ontology_contract_mode": "entities_only", "entity_type_scope": "unbounded"}, True),
        (
            {
                "ontology_contract_mode": "entities_only",
                "entity_type_scope": "unbounded",
                "allowed_entity_types": ["person"],
            },
            False,
        ),
        ({"ontology_contract_mode": "entities_only", "allowed_entity_types": ["person"]}, True),
        (
            {
                "ontology_contract_mode": "entities_and_relationships",
                "entity_type_scope": "unbounded",
            },
            False,
        ),
        (
            {
                "ontology_contract_mode": "entities_and_relationships",
                "entity_type_scope": "unbounded",
                "relationship_type_scope": "unbounded",
            },
            True,
        ),
    ],
)
def test_scope_requires_explicit_authorization(metadata, allowed):
    assert (not configuration_errors(OntologyProjectionPolicy(metadata_json=metadata))) is allowed


def test_absent_policy_is_not_a_contract():
    assert configuration_errors(None)


def test_single_source_does_not_preload_every_project_contract(db_session, project, monkeypatch):
    doc = document(db_session, project)
    preload = Mock(side_effect=AssertionError("single dispatch loaded project-wide configuration"))
    monkeypatch.setattr(
        "backend.modules.ontology.document_extraction_admission.OntologyContractBatchContext.load",
        preload,
    )
    assert (
        contract_ready_document_ids(
            db_session, project_id=project.id, tenant_id=project.tenant_id, document_ids=[doc.id]
        )
        == []
    )
    preload.assert_not_called()


def document(session: Session, project: Project) -> Document:
    doc = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Admission source",
        source_path=f"/fixture/{uuid.uuid4()}.txt",
        processing_status="complete",
        kind="text",
        chunk_count=1,
    )
    session.add(doc)
    session.commit()
    return doc


def test_materializer_blocks_before_cleanup_or_model_work(
    db_session: Session, project: Project, monkeypatch
):
    doc = document(db_session, project)
    cleanup = Mock(side_effect=AssertionError("cleanup must not run"))
    monkeypatch.setattr(
        "backend.core.ontology.provenance.contributions.cleanup_document_entity_contributions",
        cleanup,
    )
    with pytest.raises(EntitiesError, match="Configure an extraction contract"):
        materialize_entities(context=make_context(db_session, str(doc.id)))
    cleanup.assert_not_called()
    run = db_session.exec(
        select(OntologyProjectionRun).where(OntologyProjectionRun.source_asset_id == doc.id)
    ).one()
    assert run.status == "blocked"
    assert "Configure an extraction contract" in str(run.metadata_json)


def test_preview_and_all_scopes_exclude_missing_disabled_and_implicit_contracts(
    db_session: Session, project: Project, monkeypatch
):
    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.has_active_agent", lambda session: True
    )
    unconfigured = document(db_session, project)
    configured = document(db_session, project)
    implicit = document(db_session, project)
    disabled = document(db_session, project)
    configure_document_extraction(db_session, configured)
    db_session.add(
        OntologyProjectionPolicy(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="document",
            source_asset_id=implicit.id,
            target_asset_key="entities",
            metadata_json={"ontology_contract_mode": "entities_only"},
        )
    )
    db_session.add(
        OntologyProjectionPolicy(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="document",
            source_asset_id=disabled.id,
            target_asset_key="entities",
            enabled=False,
        )
    )
    db_session.commit()
    for scope in ["all", "never_run", "selected"]:
        params = dict(
            project_id=project.id,
            tenant_id=project.tenant_id,
            scope_kind=scope,
            document_ids=[unconfigured.id, configured.id, implicit.id, disabled.id],
        )
        assert resolve_batch_scope(db_session, **params) == [configured.id]
        assert count_batch_scope(db_session, **params) == 1
    assert (
        resolve_batch_scope(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            scope_kind="selected",
            document_ids=[unconfigured.id],
        )
        == []
    )


def _blocked_runs(session: Session, doc: Document) -> list[OntologyProjectionRun]:
    return list(
        session.exec(
            select(OntologyProjectionRun).where(OntologyProjectionRun.source_asset_id == doc.id)
        ).all()
    )


def _refresh_blocked(session: Session, doc: Document) -> None:
    with pytest.raises(EntitiesError):
        materialize_entities(context=make_context(session, str(doc.id)))
    session.commit()


def _contract_warnings(session: Session, doc: Document) -> int:
    return len(
        session.exec(
            select(DomainEvent)
            .where(DomainEvent.asset_id == doc.id)
            .where(DomainEvent.verb == "ontology.contract_incomplete")
        ).all()
    )


def test_a_standing_block_is_one_run_counted_per_refresh(db_session: Session, project: Project):
    doc = document(db_session, project)
    for _ in range(3):
        _refresh_blocked(db_session, doc)
    (run,) = _blocked_runs(db_session, doc)
    assert run.metadata_json[REPEAT_COUNT_KEY] == 3
    assert run.metadata_json[LAST_BLOCKED_AT_KEY]
    assert _contract_warnings(db_session, doc) == 1


def test_a_block_after_another_outcome_is_a_new_run(db_session: Session, project: Project):
    doc = document(db_session, project)
    _refresh_blocked(db_session, doc)
    db_session.add(
        OntologyProjectionRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="document",
            source_asset_id=doc.id,
            projector_id="document_entities",
            write_scope=f"document:{doc.id}",
            status="completed",
            started_at=utcnow() + timedelta(seconds=1),
        )
    )
    db_session.commit()
    _refresh_blocked(db_session, doc)
    blocked = [run for run in _blocked_runs(db_session, doc) if run.status == "blocked"]
    assert len(blocked) == 2
