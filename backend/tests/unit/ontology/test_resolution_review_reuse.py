"""Review reuse within one unchanged identity-resolution cycle."""

from __future__ import annotations

import uuid
from collections.abc import Collection, Iterator
from types import SimpleNamespace

import pytest
from sqlmodel import Session

import backend.modules.ontology.identity_resolution.fixpoint as fixpoint
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_REVIEW,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.candidates.embedding_blocking import (
    EMBEDDING_DIMENSION,
    embedding_blocked_candidate_pairs,
    refresh_entity_embeddings,
)
from backend.modules.ontology.identity_resolution.decisions.terminal_decisions import (
    reusable_open_review_pair_actions,
)
from backend.modules.permissions.data_access import resolution_authority

pytestmark = pytest.mark.unit


class _MembershipOnlyPairKeys(Collection[str]):
    """A large caller-owned key collection must not be copied or iterated."""

    def __init__(self, pair_key: str) -> None:
        self._pair_key = pair_key

    def __contains__(self, value: object) -> bool:
        return value == self._pair_key

    def __iter__(self) -> Iterator[str]:
        raise AssertionError("excluded pair keys must only be checked by membership")

    def __len__(self) -> int:
        return 1


def _contract(project: Project) -> EntityResolutionContract:
    return EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="*",
        version=1,
        enabled=True,
        strategy="probabilistic_auto",
        activation_gate_config={"enabled": True},
    )


def _run(
    project: Project,
    contract: EntityResolutionContract,
    *,
    cycle_run_id: uuid.UUID,
    graph_revision_id: uuid.UUID,
) -> EntityResolutionRun:
    return EntityResolutionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name="*",
        status="completed",
        engine="learned_cross_encoder",
        metadata_json={
            "resolution_cycle": {"cycle_run_id": str(cycle_run_id)},
            "evaluation_graph_revision_id": str(graph_revision_id),
        },
    )


def test_open_review_reuse_is_isolated_to_contract_cycle_and_graph_revision(
    db_session: Session,
    project: Project,
) -> None:
    contract = _contract(project)
    cycle_run_id = uuid.uuid4()
    graph_revision_id = uuid.uuid4()
    source_run = _run(
        project,
        contract,
        cycle_run_id=cycle_run_id,
        graph_revision_id=graph_revision_id,
    )
    current_run = _run(
        project,
        contract,
        cycle_run_id=cycle_run_id,
        graph_revision_id=graph_revision_id,
    )
    db_session.add(contract)
    db_session.flush()
    db_session.add_all([source_run, current_run])
    db_session.flush()
    left_id, right_id = sorted([uuid.uuid4(), uuid.uuid4()], key=str)
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="*",
        pair_key=f"{left_id}:{right_id}",
        source_entity_id=None,
        candidate_entity_id=None,
        source_entity_snapshot={"id": str(left_id)},
        candidate_entity_snapshot={"id": str(right_id)},
        source_kind="learned_review",
        evidence_label="insufficient_context",
        evidence_value="model review",
        status="proposed",
        resolution_run_id=source_run.id,
    )
    db_session.add(decision)
    db_session.commit()

    assert reusable_open_review_pair_actions(db_session, run=current_run) == {
        decision.pair_key: RESOLUTION_CANDIDATE_REVIEW
    }

    current_run.metadata_json = {
        **current_run.metadata_json,
        "resolution_cycle": {"cycle_run_id": str(uuid.uuid4())},
    }
    assert reusable_open_review_pair_actions(db_session, run=current_run) == {}

    current_run.metadata_json = {
        "resolution_cycle": {"cycle_run_id": str(cycle_run_id)},
        "evaluation_graph_revision_id": str(uuid.uuid4()),
    }
    assert reusable_open_review_pair_actions(db_session, run=current_run) == {}

    current_run.metadata_json = {
        "resolution_cycle": {"cycle_run_id": str(cycle_run_id)},
        "evaluation_graph_revision_id": str(graph_revision_id),
    }
    current_run.contract_id = uuid.uuid4()
    assert reusable_open_review_pair_actions(db_session, run=current_run) == {}


def test_fixpoint_reuses_reviews_only_after_a_merge_free_pass(monkeypatch) -> None:
    scripted = [
        {
            "auto_merge": 1,
            "graph_changing_decisions": 1,
            "candidates_generated": 1,
        },
        {"auto_merge": 0, "cannot_link": 1, "candidates_generated": 1},
        {"auto_merge": 0, "cannot_link": 0, "candidates_generated": 0},
    ]
    cycle_run_id = uuid.uuid4()
    reuse_flags: list[bool] = []
    seen_cycle_ids: list[uuid.UUID | None] = []

    def fake_run(_session, *, reuse_open_reviews, cycle_run_id, **_kwargs):
        index = len(reuse_flags)
        reuse_flags.append(reuse_open_reviews)
        seen_cycle_ids.append(cycle_run_id)
        return SimpleNamespace(
            run=SimpleNamespace(
                id=uuid.uuid4(),
                counts=scripted[index],
                metadata_json={},
            ),
            candidates=[],
            graph_revision=(SimpleNamespace(id=uuid.uuid4()) if index == 0 else None),
        )

    monkeypatch.setattr(fixpoint, "run_contract_resolution", fake_run)
    monkeypatch.setattr(
        fixpoint,
        "activate_entity_graph_revision",
        lambda *_args, **_kwargs: None,
    )
    # The project has no access rules, so its merges need no input review.
    monkeypatch.setattr(resolution_authority, "resolution_rules", lambda *_: [])
    session = SimpleNamespace(add=lambda _value: None)

    result = fixpoint.resolve_to_fixpoint(
        session,
        tenant_id=None,
        project_id=uuid.uuid4(),
        entity_type_name="*",
        cycle_run_id=cycle_run_id,
    )

    assert result.converged is True
    assert result.pass_count == 3
    assert reuse_flags == [False, False, True]
    assert seen_cycle_ids == [cycle_run_id] * 3


def test_carried_review_exclusion_does_not_consume_ann_frontier(
    db_session: Session,
    project: Project,
) -> None:
    names = ["Alpha Foods", "Alpha Food Co", "Alpha Foods Plant"]
    vectors: dict[str, list[float]] = {}
    for index, name in enumerate(names):
        vector = [0.0] * EMBEDDING_DIMENSION
        vector[0] = 1.0
        vector[1] = index * 0.001
        vectors[name] = vector
        db_session.add(
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="organization",
                canonical_name=name,
                aliases=[],
                properties={},
                mention_count=1,
            )
        )
    db_session.commit()

    model_version = "review-reuse-test-v1"
    refresh_entity_embeddings(
        db_session,
        lambda texts: [vectors[text.split(" | ")[0]] for text in texts],
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        model_version=model_version,
    )
    baseline = embedding_blocked_candidate_pairs(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        model_version=model_version,
        safety_cap=10,
        max_distance=0.1,
        max_candidate_pairs=100,
        frontier_k=1,
        exclude_existing_decisions=True,
    )
    excluded_pair = baseline.pair_keys[0]

    result = embedding_blocked_candidate_pairs(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        model_version=model_version,
        safety_cap=10,
        max_distance=0.1,
        max_candidate_pairs=100,
        frontier_k=1,
        exclude_existing_decisions=True,
        excluded_pair_keys=_MembershipOnlyPairKeys(excluded_pair),
    )

    assert excluded_pair not in result.pair_keys
    assert result.pair_keys
    assert result.stats["existing_decision_neighbors_skipped"] > 0
