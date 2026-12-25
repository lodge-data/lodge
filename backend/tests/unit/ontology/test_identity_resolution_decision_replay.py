from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_REJECTED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_CANNOT_LINK,
    EntityResolutionCandidate,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.decisions.decisions import (
    _write_candidate_decisions,
)
from backend.modules.ontology.identity_resolution.types import pair_key


def test_retry_reuses_identical_unfinished_same_cycle_rejection(
    db_session: Session,
    project: Project,
) -> None:
    left = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Alpha Foods",
    )
    right = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Beta Foods",
    )
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        version=3,
    )
    db_session.add_all([left, right, contract])
    db_session.flush()

    cycle_run_id = uuid.uuid4()
    evaluation_revision_id = uuid.uuid4()
    shared_metadata = {
        "resolution_cycle": {"cycle_run_id": str(cycle_run_id)},
        "evaluation_graph_revision_id": str(evaluation_revision_id),
    }
    source_run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=contract.entity_type_name,
        status="failed",
        metadata_json=shared_metadata,
    )
    retry_run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=contract.entity_type_name,
        status="running",
        metadata_json=shared_metadata,
    )
    db_session.add_all([source_run, retry_run])
    db_session.flush()

    key = pair_key(left.id, right.id)
    evidence = {
        "outcome": "distinct",
        "confidence": 0.998,
        "rationale": "Different facilities and addresses.",
        "scoring_backend": "m3",
    }
    existing = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=contract.entity_type_name,
        pair_key=key,
        source_entity_id=left.id,
        candidate_entity_id=right.id,
        source_entity_snapshot={"canonical_name": left.canonical_name},
        candidate_entity_snapshot={"canonical_name": right.canonical_name},
        source_kind="learned_sample",
        evidence_label="distinct",
        evidence_value="Different facilities and addresses.",
        status=RESOLUTION_DECISION_REJECTED,
        protected=False,
        resolution_run_id=source_run.id,
        decision_note="The adjudicator classified the entities as distinct.",
        predicted_outcome="distinct",
        predicted_confidence=0.998,
        prediction_metadata=evidence,
        resolved_outcome="distinct",
        resolution_disposition="auto_applied",
    )
    candidate = EntityResolutionCandidate(
        tenant_id=project.tenant_id,
        project_id=project.id,
        run_id=retry_run.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=contract.entity_type_name,
        pair_key=key,
        source_entity_id=left.id,
        candidate_entity_id=right.id,
        source_kind="learned_sample",
        score=0.998,
        action=RESOLUTION_CANDIDATE_CANNOT_LINK,
        explanation="The adjudicator classified the entities as distinct.",
        evidence=evidence,
    )
    db_session.add_all([existing, candidate])
    db_session.commit()
    original_updated_at = existing.updated_at

    written = _write_candidate_decisions(
        db_session,
        run=retry_run,
        candidates=[candidate],
        actor_id=None,
        apply_auto_merge=False,
    )
    db_session.commit()
    db_session.refresh(existing)
    db_session.refresh(candidate)

    assert written == 1
    assert candidate.decision_id == existing.id
    assert existing.resolution_run_id == source_run.id
    assert existing.updated_at == original_updated_at

    changed_evidence = {
        **evidence,
        "confidence": 0.997,
        "rationale": "A corrected replay found distinct operating locations.",
    }
    candidate.score = 0.997
    candidate.explanation = "The corrected adjudication still classified the entities as distinct."
    candidate.evidence = changed_evidence
    db_session.add(candidate)
    db_session.commit()

    _write_candidate_decisions(
        db_session,
        run=retry_run,
        candidates=[candidate],
        actor_id=None,
        apply_auto_merge=False,
    )
    db_session.commit()
    db_session.refresh(existing)

    assert existing.resolution_run_id == retry_run.id
    assert existing.updated_at > original_updated_at
    assert existing.predicted_confidence == 0.997
    assert existing.prediction_metadata == changed_evidence
