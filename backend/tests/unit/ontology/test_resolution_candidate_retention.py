"""Tests for contract-aware resolution candidate retention."""

from __future__ import annotations

from sqlmodel import Session

from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_STRATEGY_QA_SAMPLE,
    EntityResolutionCandidate,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.resolution.maintenance.candidate_retention import (
    prune_stale_resolution_candidates,
    prune_unretained_review_candidates,
    stale_resolution_candidate_summary,
)


def test_prunes_unlinked_unretained_review_candidates(
    db_session: Session,
    project: Project,
) -> None:
    contract = _contract(
        db_session,
        project,
        "organization",
        candidate_storage_policy={
            "mode": "aggregate_first",
            "persist_actions": ["auto_merge", "cannot_link"],
            "persist_review_samples": False,
        },
    )
    pruned = _candidate(db_session, project, contract, source_kind="splink")
    retained_auto = _candidate(
        db_session,
        project,
        contract,
        source_kind="composite_key",
        action="auto_merge",
    )
    pruned_id = pruned.id
    retained_auto_id = retained_auto.id
    db_session.commit()

    result = prune_unretained_review_candidates(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    db_session.commit()

    assert result.candidate_rows == 1
    assert result.rows_pruned == 1
    assert result.batches == 1
    assert db_session.get(EntityResolutionCandidate, pruned_id) is None
    assert db_session.get(EntityResolutionCandidate, retained_auto_id) is not None


def test_preserves_decision_linked_and_policy_retained_review_candidates(
    db_session: Session,
    project: Project,
) -> None:
    pruning_contract = _contract(
        db_session,
        project,
        "organization",
        candidate_storage_policy={"persist_review_samples": False},
    )
    retaining_contract = _contract(
        db_session,
        project,
        "publication",
        candidate_storage_policy={"persist_actions": ["review"]},
    )
    linked_decision = _decision(db_session, project, entity_type="organization")
    linked = _candidate(
        db_session,
        project,
        pruning_contract,
        source_kind="splink_sample",
        decision_id=linked_decision.id,
    )
    retained = _candidate(db_session, project, retaining_contract, source_kind="splink")
    db_session.commit()

    result = prune_unretained_review_candidates(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    db_session.commit()

    assert result.candidate_rows == 0
    assert result.decision_linked_review_rows == 1
    assert result.policy_retained_review_rows == 1
    assert db_session.get(EntityResolutionCandidate, linked.id) is not None
    assert db_session.get(EntityResolutionCandidate, retained.id) is not None


def test_dry_run_counts_without_deleting_review_candidates(
    db_session: Session,
    project: Project,
) -> None:
    contract = _contract(
        db_session,
        project,
        "organization",
        candidate_storage_policy={"persist_review_samples": False},
    )
    candidate = _candidate(db_session, project, contract, source_kind="splink")
    candidate_id = candidate.id
    db_session.commit()

    result = prune_unretained_review_candidates(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        dry_run=True,
    )
    db_session.commit()

    assert result.candidate_rows == 1
    assert result.rows_pruned == 0
    assert result.dry_run is True
    assert db_session.get(EntityResolutionCandidate, candidate_id) is not None


def test_can_limit_candidate_pruning_batches(
    db_session: Session,
    project: Project,
) -> None:
    contract = _contract(
        db_session,
        project,
        "organization",
        candidate_storage_policy={"persist_review_samples": False},
    )
    first = _candidate(db_session, project, contract, source_kind="splink")
    second = _candidate(db_session, project, contract, source_kind="calibrated_sample")
    first_id = first.id
    second_id = second.id
    db_session.commit()

    result = prune_unretained_review_candidates(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        batch_size=1,
        max_batches=1,
    )
    db_session.commit()

    remaining = [
        db_session.get(EntityResolutionCandidate, first_id),
        db_session.get(EntityResolutionCandidate, second_id),
    ]
    assert result.candidate_rows == 2
    assert result.rows_pruned == 1
    assert result.batches == 1
    assert sum(row is not None for row in remaining) == 1


def test_prunes_non_review_candidates_persisted_only_as_decision_inputs(
    db_session: Session,
    project: Project,
) -> None:
    contract = _contract(
        db_session,
        project,
        "organization",
        candidate_storage_policy={
            "mode": "aggregate_first",
            "persist_actions": ["auto_merge", "cannot_link"],
        },
    )
    candidate = _candidate(
        db_session,
        project,
        contract,
        source_kind="hard_identifier",
        action="auto_merge",
    )
    candidate_id = candidate.id
    db_session.commit()

    summary = stale_resolution_candidate_summary(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    result = prune_stale_resolution_candidates(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    db_session.commit()

    assert summary == {
        "stale_non_review_rows": 1,
        "inactive_contract_non_review_rows": 0,
        "active_policy_unretained_non_review_rows": 1,
    }
    assert result.candidate_rows == 1
    assert result.rows_pruned == 1
    assert result.active_policy_unretained_non_review_rows == 1
    assert db_session.get(EntityResolutionCandidate, candidate_id) is None


def test_retains_non_review_candidates_when_policy_explicitly_retains_action(
    db_session: Session,
    project: Project,
) -> None:
    contract = _contract(
        db_session,
        project,
        "organization",
        candidate_storage_policy={
            "mode": "aggregate_first",
            "persist_actions": ["auto_merge"],
            "retain_actions": ["auto_merge"],
        },
    )
    candidate = _candidate(
        db_session,
        project,
        contract,
        source_kind="hard_identifier",
        action="auto_merge",
    )
    candidate_id = candidate.id
    db_session.commit()

    result = prune_stale_resolution_candidates(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    db_session.commit()

    assert result.candidate_rows == 0
    assert result.rows_pruned == 0
    assert db_session.get(EntityResolutionCandidate, candidate_id) is not None


def test_retains_specialization_candidates_as_decided_relationship_outcomes(
    db_session: Session,
    project: Project,
) -> None:
    # Specialization is a decided directional relationship outcome, not a transient
    # decision input like auto_merge/cannot_link: the specialization_of relationship
    # is applied from the stored candidate. The aggregate-first stale pruner only
    # reclaims unretained auto_merge/cannot_link decision inputs, so a specialization
    # candidate must survive even when the policy retains only review candidates.
    contract = _contract(
        db_session,
        project,
        "organization",
        candidate_storage_policy={
            "mode": "aggregate_first",
            "persist_actions": ["auto_merge", "cannot_link"],
            "retain_actions": ["review"],
        },
    )
    candidate = _candidate(
        db_session,
        project,
        contract,
        source_kind="learned_specialization",
        action="specialization",
    )
    candidate_id = candidate.id
    db_session.commit()

    summary = stale_resolution_candidate_summary(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    result = prune_stale_resolution_candidates(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    db_session.commit()

    assert summary["stale_non_review_rows"] == 0
    assert summary["active_policy_unretained_non_review_rows"] == 0
    assert result.rows_pruned == 0
    assert db_session.get(EntityResolutionCandidate, candidate_id) is not None


def _contract(
    db_session: Session,
    project: Project,
    entity_type: str,
    *,
    candidate_storage_policy: dict,
) -> EntityResolutionContract:
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=entity_type,
        version=1,
        enabled=True,
        strategy=RESOLUTION_STRATEGY_QA_SAMPLE,
        hard_identifier_namespaces=[],
        weak_identifier_namespaces=[],
        candidate_storage_policy=candidate_storage_policy,
    )
    db_session.add(contract)
    db_session.flush()
    return contract


def _candidate(
    db_session: Session,
    project: Project,
    contract: EntityResolutionContract,
    *,
    source_kind: str,
    action: str = "review",
    decision_id=None,
) -> EntityResolutionCandidate:
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=contract.entity_type_name,
        status="completed",
        counts={},
    )
    db_session.add(run)
    db_session.flush()
    candidate = EntityResolutionCandidate(
        tenant_id=project.tenant_id,
        project_id=project.id,
        run_id=run.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=contract.entity_type_name,
        pair_key=f"{contract.entity_type_name}:{source_kind}:{action}:{decision_id}",
        source_kind=source_kind,
        score=0.91,
        action=action,
        explanation="test candidate",
        evidence={"score": 0.91},
        decision_id=decision_id,
    )
    db_session.add(candidate)
    db_session.flush()
    return candidate


def _decision(
    db_session: Session,
    project: Project,
    *,
    entity_type: str,
) -> EntityResolutionDecision:
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=entity_type,
        pair_key=f"{entity_type}:decision",
        source_kind="splink",
        evidence_label="splink_score",
        evidence_value="0.91",
        status="proposed",
        protected=False,
    )
    db_session.add(decision)
    db_session.flush()
    return decision
