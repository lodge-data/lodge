import uuid

import pytest
from sqlmodel import Session, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    RESOLUTION_DECISION_PROPOSED,
    RESOLUTION_DECISION_REJECTED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    GRAPH_REVISION_INACTIVE,
    RESOLUTION_CANDIDATE_AUTO_MERGE,
    RESOLUTION_CANDIDATE_CANNOT_LINK,
    RESOLUTION_CANDIDATE_REVIEW,
    EntityGraphRevision,
    EntityResolutionCandidate,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.decisions.decisions import (
    _write_candidate_decisions,
)
from backend.modules.ontology.identity_resolution.types import pair_key

pytestmark = pytest.mark.usefixtures("acting_admin")


def test_sql_candidate_decisions_preserve_terminal_decisions(
    db_session: Session,
    project: Project,
) -> None:
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="clinical_trial",
            canonical_name=f"Trial {index}",
            aliases=[],
            properties={},
            mention_count=1,
        )
        for index in range(4)
    ]
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="clinical_trial",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        hard_identifier_namespaces=["nct_id"],
        weak_identifier_namespaces=[],
    )
    db_session.add_all([*entities, contract])
    db_session.commit()

    accepted_pair_key = pair_key(entities[0].id, entities[1].id)
    protected_rejection_pair_key = pair_key(entities[2].id, entities[3].id)
    accepted = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="clinical_trial",
        pair_key=accepted_pair_key,
        source_entity_id=entities[0].id,
        candidate_entity_id=entities[1].id,
        source_entity_snapshot={"canonical_name": "accepted snapshot"},
        candidate_entity_snapshot={"canonical_name": "accepted duplicate"},
        source_kind="manual",
        evidence_label="manual",
        evidence_value="accepted",
        status=RESOLUTION_DECISION_ACCEPTED,
        protected=True,
        winner_entity_id=entities[0].id,
        retired_entity_id=entities[1].id,
        decision_note="keep accepted",
    )
    protected_rejection = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="clinical_trial",
        pair_key=protected_rejection_pair_key,
        source_entity_id=entities[2].id,
        candidate_entity_id=entities[3].id,
        source_entity_snapshot={"canonical_name": "cannot-link snapshot"},
        candidate_entity_snapshot={"canonical_name": "cannot-link duplicate"},
        source_kind="manual",
        evidence_label="manual",
        evidence_value="rejected",
        status=RESOLUTION_DECISION_REJECTED,
        protected=True,
        decision_note="keep rejected",
    )
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name="clinical_trial",
    )
    db_session.add_all([accepted, protected_rejection, run])
    db_session.commit()

    review_candidate = EntityResolutionCandidate(
        tenant_id=project.tenant_id,
        project_id=project.id,
        run_id=run.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name="clinical_trial",
        pair_key=accepted_pair_key,
        source_entity_id=entities[0].id,
        candidate_entity_id=entities[1].id,
        source_kind="splink",
        score=0.91,
        action=RESOLUTION_CANDIDATE_REVIEW,
        explanation="would otherwise propose review",
        evidence={"splink_score": 0.91},
    )
    auto_merge_candidate = EntityResolutionCandidate(
        tenant_id=project.tenant_id,
        project_id=project.id,
        run_id=run.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name="clinical_trial",
        pair_key=protected_rejection_pair_key,
        source_entity_id=entities[2].id,
        candidate_entity_id=entities[3].id,
        source_kind="hard_identifier",
        score=1.0,
        action=RESOLUTION_CANDIDATE_AUTO_MERGE,
        explanation="would otherwise auto-merge",
        evidence={"namespace": "nct_id", "normalized_value": "NCT00000001"},
    )
    db_session.add_all([review_candidate, auto_merge_candidate])
    db_session.commit()

    written = _write_candidate_decisions(
        db_session,
        run=run,
        candidates=[review_candidate, auto_merge_candidate],
        actor_id=uuid.uuid4(),
        apply_auto_merge=True,
    )
    db_session.commit()

    assert written == 2
    db_session.refresh(review_candidate)
    db_session.refresh(auto_merge_candidate)
    db_session.refresh(accepted)
    db_session.refresh(protected_rejection)

    assert review_candidate.decision_id == accepted.id
    assert auto_merge_candidate.decision_id == protected_rejection.id
    assert accepted.status == RESOLUTION_DECISION_ACCEPTED
    assert accepted.decision_note == "keep accepted"
    assert accepted.source_kind == "manual"
    assert protected_rejection.status == RESOLUTION_DECISION_REJECTED
    assert protected_rejection.protected is True
    assert protected_rejection.decision_note == "keep rejected"
    assert protected_rejection.source_kind == "manual"

    decisions = db_session.exec(select(EntityResolutionDecision)).all()
    assert {decision.id for decision in decisions} == {accepted.id, protected_rejection.id}


def test_corrected_run_supersedes_unactivated_learned_acceptance(
    db_session: Session,
    project: Project,
) -> None:
    left = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Alpha",
    )
    right = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="place",
        canonical_name="Alpha",
    )
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="*",
        version=1,
    )
    db_session.add_all([left, right, contract])
    db_session.flush()
    prior_run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=1,
        entity_type_name="*",
    )
    current_run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=1,
        entity_type_name="*",
    )
    db_session.add_all([prior_run, current_run])
    db_session.flush()
    key = pair_key(left.id, right.id)
    prior_decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="*",
        pair_key=key,
        source_entity_id=left.id,
        candidate_entity_id=right.id,
        source_entity_snapshot={},
        candidate_entity_snapshot={},
        source_kind="learned_auto",
        evidence_label="same_entity",
        evidence_value="0.99",
        status=RESOLUTION_DECISION_ACCEPTED,
        protected=True,
        resolution_disposition="auto_applied",
        resolution_run_id=prior_run.id,
        winner_entity_id=left.id,
        retired_entity_id=right.id,
    )
    corrected_candidate = EntityResolutionCandidate(
        tenant_id=project.tenant_id,
        project_id=project.id,
        run_id=current_run.id,
        contract_id=contract.id,
        contract_version=1,
        entity_type_name="*",
        pair_key=key,
        source_entity_id=left.id,
        candidate_entity_id=right.id,
        source_kind="learned_sample",
        score=0.99,
        action=RESOLUTION_CANDIDATE_REVIEW,
        evidence={"auto_merge_blocked_reasons": ["different_rigid_family"]},
    )
    db_session.add_all([prior_decision, corrected_candidate])
    db_session.commit()

    _write_candidate_decisions(
        db_session,
        run=current_run,
        candidates=[corrected_candidate],
        actor_id=uuid.uuid4(),
        apply_auto_merge=True,
    )
    db_session.commit()
    db_session.refresh(prior_decision)

    assert prior_decision.status == RESOLUTION_DECISION_PROPOSED
    assert prior_decision.protected is False
    assert prior_decision.resolution_run_id == current_run.id

    prior_decision.status = RESOLUTION_DECISION_ACCEPTED
    prior_decision.protected = True
    prior_decision.resolution_disposition = "auto_applied"
    prior_decision.source_kind = "learned_auto"
    prior_decision.resolution_run_id = prior_run.id
    prior_decision.winner_entity_id = left.id
    prior_decision.retired_entity_id = right.id
    source_revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=GRAPH_REVISION_INACTIVE,
        source_kind="entity_resolution_run",
        source_run_id=prior_run.id,
    )
    db_session.add_all([prior_decision, source_revision])
    db_session.flush()
    active_descendant = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=2,
        status=GRAPH_REVISION_ACTIVE,
        parent_revision_id=source_revision.id,
        source_kind="manual",
    )
    db_session.add(active_descendant)
    db_session.commit()

    _write_candidate_decisions(
        db_session,
        run=current_run,
        candidates=[corrected_candidate],
        actor_id=uuid.uuid4(),
        apply_auto_merge=True,
    )
    db_session.commit()
    db_session.refresh(prior_decision)

    assert prior_decision.status == RESOLUTION_DECISION_ACCEPTED
    assert prior_decision.resolution_run_id == prior_run.id


def test_sql_candidate_decisions_collapse_duplicate_pair_candidates(
    db_session: Session,
    project: Project,
) -> None:
    left = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="clinical_trial",
        canonical_name="STEP trial",
        aliases=[],
        properties={"large_payload": "x" * 4096},
        mention_count=2,
        source_documents=["doc-a", "doc-b"],
    )
    right = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="clinical_trial",
        canonical_name="STEP duplicate",
        aliases=[],
        properties={"large_payload": "y" * 4096},
        mention_count=1,
        source_documents=["doc-c"],
    )
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="clinical_trial",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        hard_identifier_namespaces=["nct_id"],
        weak_identifier_namespaces=[],
    )
    db_session.add_all([left, right, contract])
    db_session.commit()

    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name="clinical_trial",
    )
    db_session.add(run)
    db_session.commit()

    key = pair_key(left.id, right.id)
    auto_candidate = EntityResolutionCandidate(
        tenant_id=project.tenant_id,
        project_id=project.id,
        run_id=run.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name="clinical_trial",
        pair_key=key,
        source_entity_id=left.id,
        candidate_entity_id=right.id,
        source_kind="hard_identifier",
        score=1.0,
        action=RESOLUTION_CANDIDATE_AUTO_MERGE,
        explanation="matching hard identifier",
        evidence={"namespace": "nct_id", "normalized_value": "NCT00000001"},
    )
    cannot_link_candidate = EntityResolutionCandidate(
        tenant_id=project.tenant_id,
        project_id=project.id,
        run_id=run.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name="clinical_trial",
        pair_key=key,
        source_entity_id=left.id,
        candidate_entity_id=right.id,
        source_kind="hard_identifier_conflict",
        score=1.0,
        action=RESOLUTION_CANDIDATE_CANNOT_LINK,
        explanation="conflicting hard identifier",
        evidence={"namespace": "nct_id", "conflicts": [{"namespace": "doi"}]},
    )
    db_session.add_all([auto_candidate, cannot_link_candidate])
    db_session.commit()

    written = _write_candidate_decisions(
        db_session,
        run=run,
        candidates=[auto_candidate, cannot_link_candidate],
        actor_id=None,
        apply_auto_merge=True,
    )
    db_session.commit()

    assert written == 2
    db_session.refresh(auto_candidate)
    db_session.refresh(cannot_link_candidate)
    decision = db_session.exec(select(EntityResolutionDecision)).one()

    assert decision.status == RESOLUTION_DECISION_REJECTED
    assert decision.protected is False
    assert decision.resolution_disposition == "auto_applied"
    assert decision.source_kind == "hard_identifier_conflict"
    assert decision.source_entity_snapshot == {
        "id": str(left.id),
        "aliases": [],
        "entity_type": "clinical_trial",
        "mention_count": 2,
        "canonical_name": "STEP trial",
    }
    assert decision.candidate_entity_snapshot == {
        "id": str(right.id),
        "aliases": [],
        "entity_type": "clinical_trial",
        "mention_count": 1,
        "canonical_name": "STEP duplicate",
    }
    assert auto_candidate.decision_id == decision.id
    assert cannot_link_candidate.decision_id == decision.id


def test_sql_candidate_decisions_keep_full_snapshots_for_proposed_auto_merge(
    db_session: Session,
    project: Project,
) -> None:
    left = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="clinical_trial",
        canonical_name="Full review trial",
        aliases=["FRT"],
        properties={"review_context": {"phase": "III"}},
        mention_count=2,
        source_documents=["doc-review"],
    )
    right = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="clinical_trial",
        canonical_name="Full review duplicate",
        aliases=["FRD"],
        properties={"review_context": {"phase": "II"}},
        mention_count=1,
        source_documents=["doc-duplicate"],
    )
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="clinical_trial",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        hard_identifier_namespaces=["nct_id"],
        weak_identifier_namespaces=[],
    )
    db_session.add_all([left, right, contract])
    db_session.commit()

    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name="clinical_trial",
    )
    db_session.add(run)
    db_session.commit()

    candidate = EntityResolutionCandidate(
        tenant_id=project.tenant_id,
        project_id=project.id,
        run_id=run.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name="clinical_trial",
        pair_key=pair_key(left.id, right.id),
        source_entity_id=left.id,
        candidate_entity_id=right.id,
        source_kind="hard_identifier",
        score=1.0,
        action=RESOLUTION_CANDIDATE_AUTO_MERGE,
        explanation="matching hard identifier",
        evidence={
            "namespace": "nct_id",
            "normalized_value": "NCT00000002",
            "outcome": "same_entity",
            "model": "m3-test",
        },
    )
    db_session.add(candidate)
    db_session.commit()

    written = _write_candidate_decisions(
        db_session,
        run=run,
        candidates=[candidate],
        actor_id=None,
        apply_auto_merge=False,
    )
    db_session.commit()

    assert written == 1
    decision = db_session.exec(select(EntityResolutionDecision)).one()
    assert decision.status == "proposed"
    assert decision.source_entity_snapshot["properties"] == {"review_context": {"phase": "III"}}
    assert decision.source_entity_snapshot["source_documents"] == ["doc-review"]
    assert decision.candidate_entity_snapshot["properties"] == {"review_context": {"phase": "II"}}
    assert decision.candidate_entity_snapshot["source_documents"] == ["doc-duplicate"]
    assert decision.predicted_outcome == "same_entity"
    assert decision.predicted_confidence == 1.0
    assert decision.prediction_metadata["model"] == "m3-test"
    assert decision.resolved_outcome is None
    assert decision.resolution_disposition is None


def test_decisions_skip_pairs_whose_entities_were_retired_mid_run(
    db_session: Session,
    project: Project,
) -> None:
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="clinical_trial",
            canonical_name=f"Retired-race Trial {index}",
            aliases=[],
            properties={},
            mention_count=1,
        )
        for index in range(4)
    ]
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="clinical_trial",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        hard_identifier_namespaces=["nct_id"],
        weak_identifier_namespaces=[],
    )
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name="clinical_trial",
    )
    db_session.add_all([*entities, contract, run])
    db_session.commit()

    healthy_pair_key = pair_key(entities[0].id, entities[1].id)
    retired_pair_key = pair_key(entities[2].id, entities[3].id)

    def _candidate(key: str, source: Entity, candidate: Entity) -> EntityResolutionCandidate:
        return EntityResolutionCandidate(
            tenant_id=project.tenant_id,
            project_id=project.id,
            run_id=run.id,
            contract_id=contract.id,
            contract_version=contract.version,
            entity_type_name="clinical_trial",
            pair_key=key,
            source_entity_id=source.id,
            candidate_entity_id=candidate.id,
            source_kind="learned_cross_encoder",
            score=0.88,
            action=RESOLUTION_CANDIDATE_REVIEW,
            explanation="proposed while the run was still scoring",
            evidence={"outcome": "same_entity"},
        )

    healthy = _candidate(healthy_pair_key, entities[0], entities[1])
    stale = _candidate(retired_pair_key, entities[2], entities[3])
    # A concurrent operator repair retires one endpoint AFTER the candidate
    # objects were built but BEFORE the run writes decisions: the in-memory
    # candidate still carries the deleted entity id.
    retired_entity_id = entities[3].id
    db_session.delete(entities[3])
    db_session.commit()

    written = _write_candidate_decisions(
        db_session,
        run=run,
        candidates=[healthy, stale],
        actor_id=uuid.uuid4(),
        apply_auto_merge=False,
    )
    db_session.commit()

    assert written == 1
    decisions = db_session.exec(select(EntityResolutionDecision)).all()
    assert {decision.pair_key for decision in decisions} == {healthy_pair_key}
    assert all(
        retired_entity_id not in {decision.source_entity_id, decision.candidate_entity_id}
        for decision in decisions
    )
    healthy_decision = decisions[0]
    assert healthy_decision.status == RESOLUTION_DECISION_PROPOSED
