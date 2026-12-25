from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlmodel import Session

from backend.models.documents.documents import Document
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.asset_contracts import (
    CONTRACT_BLOCK_FAILURE,
    ontology_contract_block_repair_plan,
    repair_stale_ontology_contract_blocks,
)
from backend.modules.ontology.asset_contracts.service import compile_ontology_contract
from backend.tests.support.ontology_extraction_contracts import configure_document_extraction

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("acting_admin")]


def test_contract_block_repair_completes_stale_ready_document_contract(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    project: Project,
) -> None:
    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.has_active_agent",
        lambda _session: True,
    )
    document = _document(project)
    db_session.add(document)
    db_session.flush()
    stale_contract = compile_ontology_contract(
        db_session,
        project_id=project.id,
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=document.id,
        target_asset_key="document_ontology",
    )
    run = _blocked_contract_run(project, document, stale_contract.to_dict())
    db_session.add_all(
        [
            # Open-vocab document extraction requires the WILDCARD contract:
            # extracted entity types are source-defined, so a per-type
            # contract can never make the document contract ready.
            EntityResolutionContract(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type_name="*",
                strategy="deterministic_only",
                hard_identifier_namespaces=["doi"],
            ),
            run,
        ]
    )
    db_session.flush()
    configure_document_extraction(db_session, document, target_asset_key="document_ontology")
    db_session.commit()

    plan = ontology_contract_block_repair_plan(db_session, project=project)
    assert plan["summary"]["latest_contract_blocked_runs"] == 1
    assert plan["summary"]["ready_runs"] == 1
    assert plan["summary"]["repairable_runs"] == 1

    result = repair_stale_ontology_contract_blocks(db_session, project=project)
    db_session.commit()

    assert result["projection_runs_completed"] == 1
    db_session.refresh(run)
    assert run.status == "completed"
    assert run.failure_summary is None
    assert run.metadata_json["contract_blockers"] == []
    assert run.metadata_json["contract_repair"]["current_contract_status"] == "ready"
    assert run.stage_statuses["entity_projection"]["status"] == "completed"


def test_contract_block_repair_leaves_currently_blocked_contract(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    project: Project,
) -> None:
    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.has_active_agent",
        lambda _session: True,
    )
    document = _document(project)
    db_session.add(document)
    db_session.flush()
    contract = compile_ontology_contract(
        db_session,
        project_id=project.id,
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=document.id,
        target_asset_key="document_ontology",
    )
    run = _blocked_contract_run(project, document, contract.to_dict())
    db_session.add(run)
    db_session.commit()

    result = repair_stale_ontology_contract_blocks(db_session, project=project)
    db_session.commit()

    assert result["projection_runs_completed"] == 0
    assert result["projection_runs_refreshed_blocked"] == 1
    db_session.refresh(run)
    assert run.status == "blocked"
    assert run.failure_summary == CONTRACT_BLOCK_FAILURE
    assert run.metadata_json["contract_blockers"] == list(contract.blocking_errors)
    assert run.stage_statuses["entity_projection"]["details"]["reasons"] == list(
        contract.blocking_errors
    )


def _document(project: Project) -> Document:
    return Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="GLP-1 review",
        source_path="/docs/glp1-review.txt",
        processing_status="complete",
    )


def _blocked_contract_run(
    project: Project,
    document: Document,
    contract: dict,
) -> OntologyProjectionRun:
    return OntologyProjectionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DOCUMENT.value,
        source_asset_id=document.id,
        projector_id="ontology_contract",
        write_scope=f"contract:document:{document.id}:document_ontology",
        policy_id="contract:document_ontology",
        trigger_kind="event",
        status="blocked",
        stage_statuses={"entity_projection": {"status": "blocked"}},
        failure_summary=CONTRACT_BLOCK_FAILURE,
        completed_at=datetime.now(timezone.utc),
        metadata_json={
            "ontology_contract": contract,
            "contract_blockers": contract["blocking_errors"],
        },
    )
