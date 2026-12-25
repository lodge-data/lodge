from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import Session

from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.projects.projects import Project
from backend.modules.ontology.document_projectors.legacy_review_repair import (
    LEGACY_DOCUMENT_REVIEW_FAILURE,
    legacy_document_review_projection_repair_plan,
    repair_legacy_document_review_projection_blocks,
)

pytestmark = pytest.mark.unit


def test_legacy_document_review_repair_completes_contract_governed_blocks(
    db_session: Session,
    project: Project,
) -> None:
    accepted_run, accepted_decision = _legacy_blocked_run(
        project,
        entity_type="publication",
        decision_status="accepted",
    )
    proposed_run, proposed_decision = _legacy_blocked_run(
        project,
        entity_type="institution",
        decision_status="proposed",
    )
    db_session.add_all(
        [
            EntityResolutionContract(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type_name="publication",
                strategy="deterministic_only",
                version=3,
                hard_identifier_namespaces=["doi"],
            ),
            EntityResolutionContract(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type_name="institution",
                strategy="deterministic_only",
                version=3,
                hard_identifier_namespaces=["ror_id"],
            ),
            accepted_decision,
            proposed_decision,
            accepted_run,
            proposed_run,
        ]
    )
    db_session.commit()

    plan = legacy_document_review_projection_repair_plan(db_session, project=project)
    assert plan["summary"]["eligible_runs"] == 2
    assert plan["summary"]["terminal_decision_runs"] == 1
    assert plan["summary"]["exact_direct_candidate_runs"] == 1

    result = repair_legacy_document_review_projection_blocks(db_session, project=project)
    db_session.commit()

    assert result["projection_runs_completed"] == 2
    assert result["decisions_superseded"] == 1
    db_session.refresh(accepted_run)
    db_session.refresh(proposed_run)
    db_session.refresh(accepted_decision)
    db_session.refresh(proposed_decision)
    assert accepted_run.status == "completed"
    assert proposed_run.status == "completed"
    assert accepted_run.failure_summary is None
    assert proposed_run.failure_summary is None
    assert accepted_decision.status == "accepted"
    assert proposed_decision.status == "superseded"
    assert proposed_run.metadata_json["legacy_review_repair"]["contract_strategy"] == (
        "deterministic_only"
    )
    assert proposed_run.stage_statuses["entity_resolution"]["status"] == "completed"
    assert proposed_run.stage_statuses["review_decisions"]["status"] == "completed"


def test_legacy_document_review_repair_requires_enabled_contract(
    db_session: Session,
    project: Project,
) -> None:
    run, decision = _legacy_blocked_run(
        project,
        entity_type="institution",
        decision_status="proposed",
    )
    db_session.add_all([decision, run])
    db_session.commit()

    result = repair_legacy_document_review_projection_blocks(db_session, project=project)
    db_session.commit()

    assert result["eligible_runs"] == 0
    db_session.refresh(run)
    db_session.refresh(decision)
    assert run.status == "blocked"
    assert run.failure_summary == LEGACY_DOCUMENT_REVIEW_FAILURE
    assert decision.status == "proposed"


def _legacy_blocked_run(
    project: Project,
    *,
    entity_type: str,
    decision_status: str,
) -> tuple[OntologyProjectionRun, EntityResolutionDecision]:
    source_entity_id = uuid.uuid4()
    candidate_entity_id = uuid.uuid4()
    decision_id = uuid.uuid4()
    document_id = uuid.uuid4()
    resolution = {
        "decision_id": str(decision_id),
        "entity_type": entity_type,
        "candidate_entity_id": str(candidate_entity_id),
        "direct_candidate_count": 1,
        "semantic_candidate_count": 0,
        "candidates": [
            {
                "source": "direct",
                "score": 1.0,
                "match_kind": "direct_name_or_alias",
                "entity_id": str(candidate_entity_id),
            }
        ],
    }
    run = OntologyProjectionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind="document",
        source_asset_id=document_id,
        trigger_kind="agent_document_extraction",
        projector_id=f"document_entity_projector:{document_id}",
        write_scope=f"document_entity_projector:document:{document_id}",
        status="blocked",
        stage_statuses={
            "entity_resolution": {"status": "blocked"},
            "review_decisions": {"status": "pending"},
        },
        failure_summary=LEGACY_DOCUMENT_REVIEW_FAILURE,
        completed_at=datetime.now(timezone.utc),
        metadata_json={"entity_id": str(source_entity_id), "resolution": resolution},
    )
    decision = EntityResolutionDecision(
        id=decision_id,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=entity_type,
        pair_key=f"{source_entity_id}:{candidate_entity_id}",
        source_entity_snapshot={"id": str(source_entity_id)},
        candidate_entity_snapshot={"id": str(candidate_entity_id)},
        source_kind="agent_candidate",
        evidence_label="exact direct candidate",
        evidence_value=str(candidate_entity_id),
        status=decision_status,
    )
    return run, decision
