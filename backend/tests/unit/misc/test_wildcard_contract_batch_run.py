"""The wildcard ('*') contract must scope EVERY entity type in a batch run.

Regression: the blocking SQL filtered ``entity_type = :entity_type_name``
literally, so the wildcard contract scanned zero entities and every run
completed instantly with empty counts (operator-reported: Run resolution
showed no progress because there was nothing to progress through).
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
import backend.modules.ontology.identity_resolution.candidates.candidates as resolution_candidates
import backend.modules.ontology.identity_resolution.runs.runs as resolution_runs
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_PROPOSED,
    RESOLUTION_DECISION_SUPERSEDED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import (
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.candidates.scoring_backends import (
    RESOLUTION_ENGINE_LLM_JUDGE,
    PairResolutionResult,
)
from backend.modules.ontology.identity_resolution.outcomes import (
    INSUFFICIENT_CONTEXT,
    PairResolution,
)
from backend.modules.ontology.identity_resolution.runs.run_dispatch import (
    _proposed_decision_count,
)
from backend.modules.ontology.resolution.helpers import (
    supersede_open_decisions_from_older_contracts,
)

pytestmark = pytest.mark.unit

_ACTIVATION_GATE_CONFIG = {
    "enabled": True,
    "source_definition_required": False,
    "fail_on_candidate_truncation": True,
}


def _wildcard_contract(project: Project) -> EntityResolutionContract:
    return EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="*",
        version=1,
        enabled=True,
        strategy="probabilistic_auto",
        hard_identifier_namespaces=[],
        weak_identifier_namespaces=[],
        splink_blocking_config={
            "max_block_size": 10,
            "max_candidate_pairs": 100,
            "allow_sql_only_blocking": True,
        },
        candidate_storage_policy={"retain_decision_candidates": True},
        qa_sample_size=5,
        activation_gate_config=_ACTIVATION_GATE_CONFIG,
    )


def _same_name_pair(project: Project, *, entity_type: str, name: str) -> list[Entity]:
    return [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type=entity_type,
            canonical_name=name,
            aliases=[],
            properties={},
            mention_count=1,
        )
        for _ in range(2)
    ]


def test_wildcard_contract_scopes_all_entity_types(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entities = [
        *_same_name_pair(project, entity_type="organization", name="St. James"),
        *_same_name_pair(project, entity_type="person", name="Fr. John"),
    ]
    db_session.add_all(entities)
    contract = _wildcard_contract(project)
    db_session.add(contract)
    db_session.commit()

    def _fake_judge(_session, *, entities, pair_keys, **_kwargs):
        return PairResolutionResult(
            outcomes={key: PairResolution(INSUFFICIENT_CONTEXT, 0.5, "fake") for key in pair_keys},
            scoring_backend=RESOLUTION_ENGINE_LLM_JUDGE,
        )

    monkeypatch.setattr(resolution_candidates, "run_llm_judge_pair_scores", _fake_judge)
    monkeypatch.setattr(resolution_runs, "adjudicator_available", lambda _session: True)

    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
    )

    counts = result.run.counts
    # Both types are in scope: the run scanned the entities and blocking
    # produced one same-name pair per type.
    assert counts["entities_scanned"] == 4
    assert counts["candidate_pairs_considered"] >= 2
    # And the pairs actually ADJUDICATED: the pre-scoring entity loader must
    # load wildcard-scoped entities (a literal '*' filter loads zero and
    # every pair silently skips as 'missing entities' - the field failure).
    assert counts["review"] == 2
    assert counts["candidates_stored"] == 2


def _shared_doi_pair(project: Project, *, doi: str) -> list[Entity]:
    return [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="publication",
            canonical_name=f"Shared DOI publication {suffix}",
            aliases=[],
            properties={"doi": doi},
            mention_count=mentions,
        )
        for suffix, mentions in (("A", 3), ("B", 2))
    ]


def _deterministic_wildcard_contract(
    project: Project,
    *,
    hard_namespaces: list[str],
) -> EntityResolutionContract:
    return EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="*",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        hard_identifier_namespaces=hard_namespaces,
        weak_identifier_namespaces=[],
        activation_gate_config={"enabled": True},
    )


def test_wildcard_contract_single_hard_identifier_lane_yields_candidates(
    db_session: Session,
    project: Project,
) -> None:
    """Claims are concrete-typed while the wildcard run binds '*': both the
    claim and entity filters in the single-namespace hard-ID lane must be
    wildcard-aware or the lane silently yields zero candidates."""

    db_session.add_all(_shared_doi_pair(project, doi="10.7300/wildcard-single"))
    contract = _deterministic_wildcard_contract(project, hard_namespaces=["doi"])
    db_session.add(contract)
    db_session.commit()

    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        apply_auto_merge=True,
    )

    assert result.run.counts["auto_merge"] == 1
    assert result.run.counts["cannot_link"] == 0


def test_wildcard_contract_multi_hard_identifier_lane_yields_candidates(
    db_session: Session,
    project: Project,
) -> None:
    """The multi-namespace lane's entity filter is guarded, and its
    claim filter must be too: a '*' run must still block on concrete-typed
    claims."""

    db_session.add_all(_shared_doi_pair(project, doi="10.7300/wildcard-multi"))
    contract = _deterministic_wildcard_contract(project, hard_namespaces=["doi", "pmid"])
    db_session.add(contract)
    db_session.commit()

    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        apply_auto_merge=True,
    )

    assert result.run.counts["auto_merge"] == 1
    assert result.run.counts["cannot_link"] == 0


def test_protected_cannot_link_carries_across_decision_keyspaces(
    db_session: Session,
    project: Project,
) -> None:
    """A human's protected cannot-link is a promise about the PAIR: a wildcard
    run must honor one stamped under a concrete type (pre-cutover manual rows),
    and a concrete run must honor a '*'-stamped one."""
    from backend.modules.ontology.identity_resolution.decisions.terminal_decisions import (
        protected_cannot_link_pair_actions,
    )

    people = _same_name_pair(project, entity_type="person", name="Fr. John")
    orgs = _same_name_pair(project, entity_type="organization", name="St. James")
    db_session.add_all([*people, *orgs])
    db_session.flush()

    def _protected_rejection(left, right, keyspace):
        first, second = sorted([left.id, right.id], key=str)
        return EntityResolutionDecision(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name=keyspace,
            pair_key=f"{first}:{second}",
            source_entity_id=first,
            candidate_entity_id=second,
            status="rejected",
            protected=True,
            source_kind="manual",
            evidence_label="manual_review",
            evidence_value="operator decision",
            source_entity_snapshot={},
            candidate_entity_snapshot={},
        )

    concrete_row = _protected_rejection(people[0], people[1], "person")
    wildcard_row = _protected_rejection(orgs[0], orgs[1], "*")
    db_session.add_all([concrete_row, wildcard_row])
    db_session.commit()

    class _WildcardRun:
        tenant_id = project.tenant_id
        project_id = project.id
        entity_type_name = "*"
        contract_id = uuid.uuid4()

    actions = protected_cannot_link_pair_actions(db_session, run=_WildcardRun())
    assert concrete_row.pair_key in actions  # legacy concrete row honored

    class _ConcreteRun(_WildcardRun):
        entity_type_name = "organization"

    concrete_actions = protected_cannot_link_pair_actions(db_session, run=_ConcreteRun())
    assert wildcard_row.pair_key in concrete_actions  # '*' row honored


def test_automated_cannot_link_is_terminal_only_for_source_contract(
    db_session: Session,
    project: Project,
) -> None:
    from backend.models.knowledge.entity_resolution_decisions import (
        EntityResolutionDecision,
    )
    from backend.modules.ontology.identity_resolution.decisions.terminal_decisions import (
        protected_cannot_link_pair_actions,
    )

    first_contract = _wildcard_contract(project)
    first_contract.enabled = False
    db_session.add(first_contract)
    second_contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="*",
        version=2,
        enabled=True,
        strategy="probabilistic_auto",
        activation_gate_config={"enabled": True},
    )
    db_session.add(second_contract)
    db_session.flush()
    source_run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=first_contract.id,
        contract_version=first_contract.version,
        entity_type_name="*",
        status="completed",
        engine="learned_cross_encoder",
    )
    current_run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=second_contract.id,
        contract_version=second_contract.version,
        entity_type_name="*",
        status="running",
        engine="learned_cross_encoder",
    )
    db_session.add_all([source_run, current_run])
    entities = _same_name_pair(project, entity_type="organization", name="Acme")
    db_session.add_all(entities)
    db_session.flush()
    first, second = sorted([entity.id for entity in entities], key=str)
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="*",
        pair_key=f"{first}:{second}",
        source_entity_id=first,
        candidate_entity_id=second,
        status="rejected",
        protected=True,  # Legacy automated rows used this incorrectly.
        source_kind="learned_reject",
        evidence_label="distinct",
        evidence_value="model decision",
        source_entity_snapshot={},
        candidate_entity_snapshot={},
        resolution_run_id=source_run.id,
        resolution_disposition="auto_applied",
    )
    db_session.add(decision)
    db_session.commit()

    assert decision.pair_key in protected_cannot_link_pair_actions(db_session, run=source_run)
    assert decision.pair_key not in protected_cannot_link_pair_actions(db_session, run=current_run)


def test_converged_contract_supersedes_older_automated_proposals_in_same_lane(
    db_session: Session,
    project: Project,
) -> None:
    old_contract = _wildcard_contract(project)
    old_contract.enabled = False
    old_contract.entity_type_name = "food_facility"
    new_contract = _wildcard_contract(project)
    new_contract.version = 2
    new_contract.entity_type_name = "food_facility"
    db_session.add_all([old_contract, new_contract])
    db_session.flush()
    old_run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=old_contract.id,
        contract_version=old_contract.version,
        entity_type_name="food_facility",
        status="completed",
    )
    new_run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=new_contract.id,
        contract_version=new_contract.version,
        entity_type_name="food_facility",
        status="running",
    )
    db_session.add_all([old_run, new_run])
    entities = _same_name_pair(project, entity_type="food_facility", name="Acme")
    db_session.add_all(entities)
    db_session.flush()
    first, second = sorted([entity.id for entity in entities], key=str)
    stale = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="*",
        pair_key=f"{first}:{second}",
        source_entity_id=first,
        candidate_entity_id=second,
        source_entity_snapshot={},
        candidate_entity_snapshot={},
        source_kind="learned_sample",
        evidence_label="same_entity",
        evidence_value="old blocked run",
        status=RESOLUTION_DECISION_PROPOSED,
        resolution_run_id=old_run.id,
    )
    db_session.add(stale)
    db_session.commit()

    assert _proposed_decision_count(db_session, run=new_run) == 0
    assert supersede_open_decisions_from_older_contracts(db_session, run=new_run) == 1
    db_session.commit()
    db_session.refresh(stale)
    assert stale.status == RESOLUTION_DECISION_SUPERSEDED


def test_wildcard_supersession_preserves_enabled_concrete_contract_proposals(
    db_session: Session,
    project: Project,
) -> None:
    wildcard = _wildcard_contract(project)
    concrete = _wildcard_contract(project)
    concrete.entity_type_name = "food_facility"
    db_session.add_all([wildcard, concrete])
    db_session.flush()
    wildcard_run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=wildcard.id,
        contract_version=wildcard.version,
        entity_type_name="*",
        status="running",
    )
    concrete_run = EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=concrete.id,
        contract_version=concrete.version,
        entity_type_name="food_facility",
        status="completed",
    )
    db_session.add_all([wildcard_run, concrete_run])
    entities = _same_name_pair(project, entity_type="food_facility", name="Acme")
    db_session.add_all(entities)
    db_session.flush()
    first, second = sorted([entity.id for entity in entities], key=str)
    active_proposal = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="food_facility",
        pair_key=f"{first}:{second}",
        source_entity_id=first,
        candidate_entity_id=second,
        source_entity_snapshot={},
        candidate_entity_snapshot={},
        source_kind="learned_sample",
        evidence_label="insufficient_context",
        evidence_value="enabled concrete contract review",
        status=RESOLUTION_DECISION_PROPOSED,
        resolution_run_id=concrete_run.id,
    )
    db_session.add(active_proposal)
    db_session.commit()

    assert supersede_open_decisions_from_older_contracts(db_session, run=wildcard_run) == 0
    db_session.refresh(active_proposal)
    assert active_proposal.status == RESOLUTION_DECISION_PROPOSED
