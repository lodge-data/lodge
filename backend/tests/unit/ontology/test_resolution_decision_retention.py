"""Tests for contract-aware resolution decision retention."""

from __future__ import annotations

from sqlmodel import Session

from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    RESOLUTION_DECISION_PROPOSED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_STRATEGY_QA_SAMPLE,
    EntityResolutionContract,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.resolution.maintenance.decision_retention import (
    prune_unretained_review_decisions,
)


def test_prunes_unretained_splink_review_decisions(
    db_session: Session,
    project: Project,
) -> None:
    _contract(
        db_session,
        project,
        "organization",
        candidate_storage_policy={
            "mode": "aggregate_first",
            "persist_actions": ["auto_merge", "cannot_link"],
            "persist_review_samples": False,
        },
    )
    pruned = _decision(db_session, project, entity_type="organization", source_kind="splink")
    retained_hard_id = _decision(
        db_session,
        project,
        entity_type="organization",
        source_kind="hard_identifier",
    )
    retained_accepted = _decision(
        db_session,
        project,
        entity_type="organization",
        source_kind="splink",
        status=RESOLUTION_DECISION_ACCEPTED,
    )
    pruned_id = pruned.id
    retained_hard_id_id = retained_hard_id.id
    retained_accepted_id = retained_accepted.id
    db_session.commit()

    result = prune_unretained_review_decisions(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    db_session.commit()

    assert result.candidate_decisions == 1
    assert result.decisions_pruned == 1
    assert result.batches == 1
    assert db_session.get(EntityResolutionDecision, pruned_id) is None
    assert db_session.get(EntityResolutionDecision, retained_hard_id_id) is not None
    assert db_session.get(EntityResolutionDecision, retained_accepted_id) is not None


def test_preserves_protected_and_policy_retained_review_decisions(
    db_session: Session,
    project: Project,
) -> None:
    _contract(
        db_session,
        project,
        "organization",
        candidate_storage_policy={
            "mode": "aggregate_first",
            "persist_actions": ["auto_merge", "cannot_link"],
            "persist_review_samples": False,
        },
    )
    _contract(
        db_session,
        project,
        "publication",
        candidate_storage_policy={
            "mode": "aggregate_first",
            "persist_actions": ["auto_merge", "review"],
            "persist_review_samples": True,
        },
    )
    protected = _decision(
        db_session,
        project,
        entity_type="organization",
        source_kind="splink_sample",
        protected=True,
    )
    retained_by_policy = _decision(
        db_session,
        project,
        entity_type="publication",
        source_kind="splink_sample",
    )
    db_session.commit()

    result = prune_unretained_review_decisions(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    db_session.commit()

    assert result.candidate_decisions == 0
    assert result.decisions_pruned == 0
    assert result.protected_review_decisions == 1
    assert result.policy_retained_review_decisions == 1
    assert db_session.get(EntityResolutionDecision, protected.id) is not None
    assert db_session.get(EntityResolutionDecision, retained_by_policy.id) is not None


def test_dry_run_counts_without_deleting_review_decisions(
    db_session: Session,
    project: Project,
) -> None:
    _contract(
        db_session,
        project,
        "organization",
        candidate_storage_policy={"persist_review_samples": False},
    )
    decision = _decision(db_session, project, entity_type="organization", source_kind="splink")
    db_session.commit()

    result = prune_unretained_review_decisions(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        dry_run=True,
    )
    db_session.commit()

    assert result.candidate_decisions == 1
    assert result.decisions_pruned == 0
    assert result.batches == 0
    assert result.dry_run is True
    assert db_session.get(EntityResolutionDecision, decision.id) is not None


def test_can_limit_decision_pruning_batches(
    db_session: Session,
    project: Project,
) -> None:
    _contract(
        db_session,
        project,
        "organization",
        candidate_storage_policy={"persist_review_samples": False},
    )
    first = _decision(db_session, project, entity_type="organization", source_kind="splink")
    second = _decision(
        db_session,
        project,
        entity_type="organization",
        source_kind="calibrated_sample",
    )
    first_id = first.id
    second_id = second.id
    db_session.commit()

    result = prune_unretained_review_decisions(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        batch_size=1,
        max_batches=1,
    )
    db_session.commit()

    remaining = [
        db_session.get(EntityResolutionDecision, first_id),
        db_session.get(EntityResolutionDecision, second_id),
    ]
    assert result.candidate_decisions == 2
    assert result.decisions_pruned == 1
    assert result.batches == 1
    assert sum(row is not None for row in remaining) == 1


def test_uses_latest_enabled_contract_decision_policy(
    db_session: Session,
    project: Project,
) -> None:
    _contract(
        db_session,
        project,
        "organization",
        version=1,
        candidate_storage_policy={"persist_review_samples": False},
    )
    _contract(
        db_session,
        project,
        "organization",
        version=2,
        candidate_storage_policy={"persist_actions": ["review"]},
    )
    decision = _decision(db_session, project, entity_type="organization", source_kind="splink")
    decision_id = decision.id
    db_session.commit()

    result = prune_unretained_review_decisions(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    db_session.commit()

    assert result.candidate_decisions == 0
    assert result.policy_retained_review_decisions == 1
    assert db_session.get(EntityResolutionDecision, decision_id) is not None


def _contract(
    db_session: Session,
    project: Project,
    entity_type: str,
    *,
    candidate_storage_policy: dict,
    version: int = 1,
) -> EntityResolutionContract:
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=entity_type,
        version=version,
        enabled=True,
        strategy=RESOLUTION_STRATEGY_QA_SAMPLE,
        hard_identifier_namespaces=[],
        weak_identifier_namespaces=[],
        candidate_storage_policy=candidate_storage_policy,
    )
    db_session.add(contract)
    db_session.flush()
    return contract


def _decision(
    db_session: Session,
    project: Project,
    *,
    entity_type: str,
    source_kind: str,
    status: str = RESOLUTION_DECISION_PROPOSED,
    protected: bool = False,
) -> EntityResolutionDecision:
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=entity_type,
        pair_key=f"{entity_type}:{source_kind}:{status}:{protected}",
        source_kind=source_kind,
        evidence_label="splink_score",
        evidence_value="0.91",
        status=status,
        protected=protected,
        source_entity_snapshot={"id": "left", "properties": {"large": "payload"}},
        candidate_entity_snapshot={"id": "right", "properties": {"large": "payload"}},
    )
    db_session.add(decision)
    db_session.flush()
    return decision
