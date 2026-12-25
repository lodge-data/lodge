from __future__ import annotations

import pytest
from sqlmodel import Session

import backend.modules.ontology.identity_resolution as identity_resolution
import backend.modules.ontology.identity_resolution.candidates.candidates as candidates
import backend.modules.ontology.identity_resolution.runs.runs as resolution_runs
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_REVIEW,
    RESOLUTION_CANDIDATE_SPECIALIZATION,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.candidates.scoring_backends import (
    RESOLUTION_ENGINE_LLM_JUDGE,
    PairResolutionResult,
)
from backend.modules.ontology.identity_resolution.decisions.terminal_decisions import (
    existing_specialization_pair_actions,
)
from backend.modules.ontology.identity_resolution.outcomes import (
    SPECIALIZATION_LEFT_TO_RIGHT,
    PairResolution,
)
from backend.modules.ontology.specialization import SPECIALIZATION_RELATIONSHIP_TYPE

pytestmark = pytest.mark.unit


def _type(
    project: Project,
    name: str,
    parent_type: str | None = None,
) -> EntityTypeDefinition:
    return EntityTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        display_name=name.replace("_", " ").title(),
        parent_type=parent_type,
    )


def _entity(project: Project, entity_type: str, name: str) -> Entity:
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        aliases=[],
        properties={},
        mention_count=1,
    )


def _contract(project: Project) -> EntityResolutionContract:
    return EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="*",
        version=1,
        enabled=True,
        strategy="probabilistic_auto",
        hard_identifier_namespaces=[],
        weak_identifier_namespaces=[],
        cannot_link_rules=[],
        splink_blocking_config={
            "allow_sql_only_blocking": True,
            "max_block_size": 10,
            "max_candidate_pairs": 100,
        },
        candidate_storage_policy={"retain_decision_candidates": True},
        activation_gate_config={"enabled": True, "source_definition_required": False},
    )


def test_specialization_with_undefined_cross_type_endpoint_is_retained_for_review(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    contract = _contract(project)
    left = _entity(project, "unknown_record", "Shared record")
    right = _entity(project, "food_product", "Shared record")
    db_session.add_all(
        [
            _type(project, "offering"),
            _type(project, "food_product", "offering"),
            left,
            right,
            contract,
        ]
    )
    db_session.commit()

    def fake_judge(_session, *, pair_keys, **_kwargs):
        return PairResolutionResult(
            outcomes={
                key: PairResolution(SPECIALIZATION_LEFT_TO_RIGHT, 0.99, "fake")
                for key in pair_keys
            },
            scoring_backend=RESOLUTION_ENGINE_LLM_JUDGE,
        )

    monkeypatch.setattr(candidates, "run_llm_judge_pair_scores", fake_judge)
    monkeypatch.setattr(resolution_runs, "adjudicator_available", lambda _session: True)

    result = identity_resolution.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
    )

    assert len(result.candidates) == 1
    candidate = result.candidates[0]
    assert candidate.action == RESOLUTION_CANDIDATE_REVIEW
    assert candidate.evidence["outcome"] == SPECIALIZATION_LEFT_TO_RIGHT
    blocked_reason = candidate.evidence["specialization_blocked_reason"]
    assert "food_product" in blocked_reason
    assert "unknown_record" in blocked_reason
    assert result.run.counts["specialization"] == 0
    assert result.run.counts["review_total"] == 1


def test_registered_cross_family_specialization_is_retained_as_specialization(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    contract = _contract(project)
    left = _entity(project, "food_facility", "Acme Foods")
    right = _entity(project, "organization", "Acme Foods")
    db_session.add_all(
        [
            _type(project, "place"),
            _type(project, "facility", "place"),
            _type(project, "food_facility", "facility"),
            _type(project, "actor"),
            _type(project, "organization", "actor"),
            left,
            right,
            contract,
        ]
    )
    db_session.commit()

    def fake_judge(_session, *, pair_keys, **_kwargs):
        return PairResolutionResult(
            outcomes={
                key: PairResolution(SPECIALIZATION_LEFT_TO_RIGHT, 0.99, "facility facet")
                for key in pair_keys
            },
            scoring_backend=RESOLUTION_ENGINE_LLM_JUDGE,
        )

    monkeypatch.setattr(candidates, "run_llm_judge_pair_scores", fake_judge)
    monkeypatch.setattr(resolution_runs, "adjudicator_available", lambda _session: True)

    result = identity_resolution.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
    )

    assert len(result.candidates) == 1
    candidate = result.candidates[0]
    assert candidate.action == RESOLUTION_CANDIDATE_SPECIALIZATION
    assert candidate.evidence["specialization_blocked_reason"] is None
    assert result.run.counts["specialization"] == 1
    assert result.run.counts["review_total"] == 0


def test_accepted_specialization_relationship_is_a_terminal_pair(
    db_session: Session,
    project: Project,
) -> None:
    contract = _contract(project)
    child = _entity(project, "organization", "Division")
    parent = _entity(project, "organization", "Company")
    db_session.add_all([contract, child, parent])
    db_session.flush()
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=child.id,
        to_entity_id=parent.id,
        relationship_type=SPECIALIZATION_RELATIONSHIP_TYPE,
        review_status="accepted",
    )
    run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name="*",
    )
    db_session.add_all([relationship, run])
    db_session.commit()

    pair_key = ":".join(sorted([str(child.id), str(parent.id)]))
    assert existing_specialization_pair_actions(db_session, run=run) == {
        pair_key: RESOLUTION_CANDIDATE_SPECIALIZATION
    }

    relationship.review_status = "rejected"
    db_session.add(relationship)
    db_session.commit()
    assert existing_specialization_pair_actions(db_session, run=run) == {}

    relationship.review_status = "suppressed"
    db_session.add(relationship)
    db_session.commit()
    assert existing_specialization_pair_actions(db_session, run=run) == {
        pair_key: RESOLUTION_CANDIDATE_SPECIALIZATION
    }
