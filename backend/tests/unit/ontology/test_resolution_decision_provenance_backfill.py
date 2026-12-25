from __future__ import annotations

from sqlmodel import Session, col, select

import backend.modules.ontology.identity_resolution as ir
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_REVIEW,
    EntityResolutionCandidate,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.resolution.maintenance.provenance_backfill import (
    backfill_review_decision_resolution_provenance,
)
from backend.scripts.ontology.ontology_resolution_decision_provenance_backfill import _exit_code


def test_backfill_review_decision_resolution_provenance_links_contract_candidate(
    db_session: Session,
    project: Project,
) -> None:
    left = _entity(project, entity_type="publication", name="GLP-1 Review")
    right = _entity(project, entity_type="publication", name="GLP-1 Review")
    contract = _contract(project, entity_type="publication", namespace="doi")
    db_session.add_all([left, right, contract])
    db_session.flush()
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="publication",
        pair_key=ir.pair_key(left.id, right.id),
        source_entity_id=left.id,
        candidate_entity_id=right.id,
        source_entity_snapshot={"id": str(left.id), "canonical_name": left.canonical_name},
        candidate_entity_snapshot={"id": str(right.id), "canonical_name": right.canonical_name},
        source_kind="agent_candidate",
        evidence_label="name_candidate",
        evidence_value="review-backed publication title match",
        status="accepted",
        protected=True,
    )
    db_session.add(decision)
    db_session.commit()

    dry_run = backfill_review_decision_resolution_provenance(
        db_session,
        project=project,
        dry_run=True,
    )
    assert dry_run["decision_count"] == 1
    assert dry_run["candidate_count"] == 1
    assert db_session.get(EntityResolutionDecision, decision.id).resolution_run_id is None

    result = backfill_review_decision_resolution_provenance(
        db_session,
        project=project,
        dry_run=False,
    )
    db_session.commit()

    assert result["decision_count"] == 1
    assert result["candidate_count"] == 1
    updated = db_session.get(EntityResolutionDecision, decision.id)
    assert updated.resolution_run_id is not None
    run = db_session.get(EntityResolutionRun, updated.resolution_run_id)
    assert run.engine == "manual_review_backfill"
    assert run.contract_id == contract.id
    candidate = db_session.exec(
        select(EntityResolutionCandidate).where(
            col(EntityResolutionCandidate.decision_id) == decision.id
        )
    ).one()
    assert candidate.run_id == run.id
    assert candidate.contract_id == contract.id
    assert candidate.action == RESOLUTION_CANDIDATE_REVIEW


def test_backfill_review_decision_resolution_provenance_counts_skipped_decisions(
    db_session: Session,
    project: Project,
) -> None:
    left = _entity(project, entity_type="publication", name="GLP-1 Review")
    right = _entity(project, entity_type="publication", name="GLP-1 Review")
    db_session.add_all([left, right])
    db_session.flush()
    db_session.add(
        EntityResolutionDecision(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="publication",
            pair_key=ir.pair_key(left.id, right.id),
            source_entity_id=left.id,
            candidate_entity_id=right.id,
            source_entity_snapshot={"id": str(left.id), "canonical_name": left.canonical_name},
            candidate_entity_snapshot={
                "id": str(right.id),
                "canonical_name": right.canonical_name,
            },
            source_kind="agent_candidate",
            evidence_label="name_candidate",
            evidence_value="review-backed publication title match",
            status="accepted",
            protected=True,
        )
    )
    db_session.commit()

    result = backfill_review_decision_resolution_provenance(
        db_session,
        project=project,
        dry_run=True,
    )

    assert result["decision_count"] == 1
    assert result["candidate_count"] == 0
    assert result["entity_types"] == [
        {
            "entity_type": "publication",
            "status": "skipped",
            "reason": "missing_active_contract",
            "decision_count": 1,
            "candidate_count": 0,
            "run_id": None,
        }
    ]


def test_provenance_backfill_strict_exit_codes() -> None:
    assert (
        _exit_code(
            {"backfill": {"decision_count": 1, "candidate_count": 1}},
            apply=False,
            strict=True,
        )
        == 2
    )
    assert (
        _exit_code(
            {"backfill": {"decision_count": 1, "candidate_count": 1}},
            apply=True,
            strict=True,
        )
        == 0
    )
    assert (
        _exit_code(
            {"backfill": {"decision_count": 1, "candidate_count": 0}},
            apply=True,
            strict=True,
        )
        == 2
    )


def _entity(project: Project, *, entity_type: str, name: str) -> Entity:
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        aliases=[],
        properties={},
        mention_count=1,
    )


def _contract(project: Project, *, entity_type: str, namespace: str) -> EntityResolutionContract:
    return EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=entity_type,
        version=1,
        enabled=True,
        strategy="deterministic_only",
        identifier_role_config={
            "namespaces": [{"namespace": namespace, "role": "entity_unique"}],
        },
    )
