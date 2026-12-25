"""Outcome-driven candidate retention for aggregate-first resolution runs.

The categorical resolver adjudicates each pair into one of the five
RESOLUTION_OUTCOMES; ``insufficient_context`` (and a guard-blocked ``same_entity``)
routes to the review action. These tests pin which actions persist as retained
review candidates versus transient decision inputs. There is no numeric score or
threshold any more, so the adjudicator is the served M3 reranker stand-in.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session, col, select

import backend.modules.ontology.identity_resolution as ir
import backend.modules.ontology.identity_resolution.candidates.candidates as resolution_candidates
import backend.modules.ontology.identity_resolution.runs.runs as resolution_runs
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.candidates.candidate_retention import (
    should_persist_decision_candidate,
)
from backend.modules.ontology.identity_resolution.candidates.scoring_backends import (
    RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER,
    PairResolutionResult,
)
from backend.modules.ontology.identity_resolution.outcomes import (
    INSUFFICIENT_CONTEXT,
    PairResolution,
)


def _patch_m3_review(monkeypatch: pytest.MonkeyPatch) -> None:
    """Serve M3 and make it rule every pair ``insufficient_context`` (review)."""

    monkeypatch.setattr(resolution_runs, "learned_scorer_remote_url", lambda: "http://gpu:8009")
    monkeypatch.setattr(
        resolution_candidates, "learned_scorer_remote_url", lambda: "http://gpu:8009"
    )
    monkeypatch.setattr(resolution_runs, "adjudicator_available", lambda _session: True)

    def fake_learned(*, model_path, entities, pair_keys, remote_url, render_version, **_kwargs):
        return PairResolutionResult(
            outcomes={key: PairResolution(INSUFFICIENT_CONTEXT, 0.0) for key in pair_keys},
            scoring_backend=RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER,
        )

    monkeypatch.setattr(resolution_candidates, "run_learned_pair_scores", fake_learned)
    monkeypatch.setattr(
        resolution_candidates,
        "validate_remote_scorer_contract",
        lambda *_args, **_kwargs: {},
    )
    monkeypatch.setattr(
        resolution_candidates,
        "remote_scorer_outcome_thresholds",
        lambda _url: {},
    )


def test_persist_actions_are_decision_inputs_not_retention_actions(
    db_session: Session,
    project: Project,
) -> None:
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        version=1,
        enabled=True,
        strategy="probabilistic_auto",
        hard_identifier_namespaces=[],
        weak_identifier_namespaces=[],
        candidate_storage_policy={
            "mode": "aggregate_first",
            "persist_actions": ["auto_merge", "review"],
            "retain_actions": ["review"],
        },
    )

    assert should_persist_decision_candidate(contract, "auto_merge") is True
    assert should_persist_decision_candidate(contract, "review") is True
    assert should_persist_decision_candidate(contract, "cannot_link") is False


def test_aggregate_first_review_pairs_do_not_become_decisions(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With ``persist_review_samples=False`` the contract keeps no review queue: the
    three review-band pairs are counted but neither persisted as candidates nor
    written as decisions (a deliberate opt-out, not a volume cap)."""

    _patch_m3_review(monkeypatch)
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="organization",
            canonical_name="Novo Nordisk",
            aliases=[],
            properties={},
            mention_count=1,
        )
        for _ in range(3)
    ]
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        version=1,
        enabled=True,
        strategy="qa_sample",
        hard_identifier_namespaces=[],
        weak_identifier_namespaces=[],
        splink_blocking_config={
            "allow_sql_only_blocking": True,
            "max_block_size": 10,
            "max_candidate_pairs": 100,
        },
        qa_sample_size=1,
        activation_gate_config={
            "enabled": True,
            "source_definition_required": False,
            "fail_on_candidate_truncation": True,
        },
        candidate_storage_policy={
            "mode": "aggregate_first",
            "persist_actions": ["auto_merge", "cannot_link"],
            "persist_review_samples": False,
        },
    )
    db_session.add_all([*entities, contract])
    db_session.commit()

    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
    )

    assert result.run.counts["candidate_pairs_considered"] == 3
    assert result.run.counts["review_total"] == 3
    assert result.run.counts["review_samples_stored"] == 0
    assert result.candidates == []
    assert (
        db_session.exec(
            select(EntityResolutionDecision)
            .where(col(EntityResolutionDecision.project_id) == project.id)
            .where(col(EntityResolutionDecision.entity_type_name) == "organization")
        ).all()
        == []
    )


def test_review_candidates_are_never_dropped_regardless_of_qa_sample_size(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Three identical-name entities produce three review-band pairs. Even with a
    # tiny qa_sample_size, ALL of them must persist and reach adjudication --
    # review-band pairs are undecided merge decisions, so a cap that dropped any
    # would be silent data loss. qa_sample_size no longer caps the review queue.
    _patch_m3_review(monkeypatch)
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="organization",
            canonical_name="Acme Corp",
            aliases=[],
            properties={},
            mention_count=1,
        )
        for _ in range(3)
    ]
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        version=1,
        enabled=True,
        strategy="qa_sample",
        hard_identifier_namespaces=[],
        weak_identifier_namespaces=[],
        splink_blocking_config={
            "allow_sql_only_blocking": True,
            "max_block_size": 10,
            "max_candidate_pairs": 100,
        },
        qa_sample_size=1,
        activation_gate_config={
            "enabled": True,
            "source_definition_required": False,
            "fail_on_candidate_truncation": True,
        },
        # Persistence enabled (no persist_review_samples=False). qa_sample_size=1
        # must NOT cap the review queue: all three review pairs persist.
        candidate_storage_policy={},
    )
    db_session.add_all([*entities, contract])
    db_session.commit()

    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
    )

    assert result.run.counts["review_total"] == 3
    # Every review-band pair persisted despite qa_sample_size=1; nothing dropped.
    assert result.run.counts["review_samples_stored"] == 3
    assert "review_dropped_over_cap" not in result.run.counts
