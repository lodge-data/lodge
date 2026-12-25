"""Source-contract filtering at the probabilistic candidate boundary."""

from __future__ import annotations

import pytest
from sqlmodel import Session

import backend.modules.ontology.identity_resolution as identity_resolution
import backend.modules.ontology.identity_resolution.candidates.candidates as candidates
import backend.modules.ontology.identity_resolution.runs.runs as resolution_runs
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
    EntityResolutionContract,
)
from backend.models.projects.projects import Project

pytestmark = pytest.mark.unit


def _contract(project: Project, *, entity_type_name: str) -> EntityResolutionContract:
    return EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=entity_type_name,
        version=1,
        enabled=True,
        strategy="probabilistic_auto",
        hard_identifier_namespaces=[],
        cannot_link_rules=[],
        weak_identifier_namespaces=[],
        splink_blocking_config={
            "allow_sql_only_blocking": True,
            "max_block_size": 10,
            "max_candidate_pairs": 100,
        },
        candidate_storage_policy={"retain_decision_candidates": True},
        qa_sample_size=5,
        activation_gate_config={
            "enabled": True,
            "source_definition_required": False,
            "fail_on_candidate_truncation": True,
        },
        metadata_json={},
    )


def test_wildcard_run_does_not_persist_source_contract_excluded_pairs(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wildcard_contract = _contract(project, entity_type_name="*")
    source_contract = _contract(project, entity_type_name="food_facility")
    source_contract.strategy = RESOLUTION_STRATEGY_DETERMINISTIC_ONLY
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="food_facility",
            canonical_name="Acme Foods",
            aliases=[],
            properties={},
            mention_count=1,
        )
        for _ in range(2)
    ]
    db_session.add_all([*entities, wildcard_contract, source_contract])
    db_session.commit()
    monkeypatch.setattr(resolution_runs, "adjudicator_available", lambda _session: True)

    def _unexpected_adjudication(*_args, **_kwargs):
        raise AssertionError("source-contract-excluded pairs must not reach adjudication")

    monkeypatch.setattr(candidates, "run_llm_judge_pair_scores", _unexpected_adjudication)

    result = identity_resolution.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=wildcard_contract.id,
    )

    assert result.run.counts["candidate_pairs_skipped_source_contract"] == 1
    assert result.run.counts["review"] == 0
    assert result.run.counts["candidates_stored"] == 0
    assert list(result.candidates) == []
