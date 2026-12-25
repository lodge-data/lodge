"""Pairs the binary Fellegi-Sunter lane leaves undecided go to an adjudicator.

FS decides only the pairs it is confident about. Every other pair goes to M3,
or to the LLM judge when M3 is not served, whatever the contract's
``review_mode`` says. People get those pairs only when no adjudicator exists.
The retired ``binary_fs_scorer.undecided_pairs`` key used to send them straight
to review with a judge available; it is no longer read.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
import backend.modules.ontology.identity_resolution.candidates.adjudication as adjudication
import backend.modules.ontology.identity_resolution.candidates.candidates as resolution_candidates
import backend.modules.ontology.identity_resolution.runs.runs as resolution_runs
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_CANNOT_LINK,
    RESOLUTION_CANDIDATE_REVIEW,
    REVIEW_MODE_MANUAL,
    EntityResolutionContract,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.candidates.probabilistic_fs import (
    BinaryFSConfig,
)
from backend.modules.ontology.identity_resolution.candidates.scoring_backends import (
    RESOLUTION_ENGINE_HUMAN_REVIEW,
    RESOLUTION_ENGINE_LLM_JUDGE,
    RESOLUTION_ENGINE_PROBABILISTIC_FS,
    PairResolutionResult,
)
from backend.modules.ontology.identity_resolution.outcomes import (
    DISTINCT,
    INSUFFICIENT_CONTEXT,
    PairResolution,
)
from backend.modules.ontology.identity_resolution.runs.contract_preflight import (
    validated_resolution_contract,
)

pytestmark = pytest.mark.unit


def _fs_block(**overrides: object) -> dict[str, object]:
    block: dict[str, object] = {
        "enabled": True,
        "acknowledged_binary_entity_type": True,
        "comparisons": [{"field": "canonical_name"}],
    }
    block.update(overrides)
    return block


def test_the_retired_undecided_route_is_not_read() -> None:
    config = BinaryFSConfig.from_contract_metadata(
        {"binary_fs_scorer": _fs_block(undecided_pairs="human_review")}
    )

    assert config.enabled
    assert not hasattr(config, "routes_undecided_to_review")


def _contract(project: Project, fs_block: dict[str, object]) -> EntityResolutionContract:
    return EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        version=1,
        enabled=True,
        strategy="probabilistic_auto",
        review_mode=REVIEW_MODE_MANUAL,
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
        metadata_json={"binary_fs_scorer": fs_block},
    )


def _entities(project: Project) -> list[Entity]:
    return [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="organization",
            canonical_name="Acme Corporation",
            aliases=[],
            properties={},
            mention_count=1,
        )
        for _ in range(2)
    ]


def _no_m3(monkeypatch: pytest.MonkeyPatch) -> None:
    def _forbidden(*_args: object, **_kwargs: object) -> PairResolutionResult:
        raise AssertionError("M3 is not served in this test")

    monkeypatch.setattr(resolution_runs, "learned_scorer_remote_url", lambda: None)
    monkeypatch.setattr(resolution_candidates, "learned_scorer_remote_url", lambda: None)
    monkeypatch.setattr(resolution_candidates, "run_learned_pair_scores", _forbidden)


def _judge_says_distinct(monkeypatch: pytest.MonkeyPatch) -> list[set[str]]:
    judged: list[set[str]] = []

    def _judge(_session: Session, *, pair_keys: set[str], **_kwargs: object):
        judged.append(set(pair_keys))
        return PairResolutionResult(
            outcomes={
                key: PairResolution(DISTINCT, 0.97, "judge", "gpt-6-luna") for key in pair_keys
            },
            scoring_backend=RESOLUTION_ENGINE_LLM_JUDGE,
        )

    monkeypatch.setattr(resolution_runs, "adjudicator_available", lambda _session: True)
    monkeypatch.setattr(resolution_candidates, "run_llm_judge_pair_scores", _judge)
    return judged


def _fs_decides_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        adjudication,
        "run_binary_fs_pair_scores",
        lambda **_kwargs: PairResolutionResult(
            outcomes={}, scoring_backend=RESOLUTION_ENGINE_PROBABILISTIC_FS
        ),
    )


def _run(session: Session, project: Project, contract: EntityResolutionContract):
    return ir.run_contract_resolution(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
    )


@pytest.mark.parametrize("legacy_route", [None, "human_review"])
def test_manual_review_mode_with_a_judge_selects_the_judge(
    db_session: Session,
    project: Project,
    legacy_route: str | None,
) -> None:
    overrides = {} if legacy_route is None else {"undecided_pairs": legacy_route}
    contract = _contract(project, _fs_block(**overrides))
    db_session.add(contract)
    db_session.commit()

    _, engine = validated_resolution_contract(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        adjudicator_check=lambda _session: True,
        legacy_scorer_url=lambda: None,
    )

    assert engine == RESOLUTION_ENGINE_LLM_JUDGE


def test_without_any_adjudicator_the_engine_is_human_review(
    db_session: Session,
    project: Project,
) -> None:
    contract = _contract(project, _fs_block(undecided_pairs="human_review"))
    db_session.add(contract)
    db_session.commit()

    _, engine = validated_resolution_contract(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        adjudicator_check=lambda _session: False,
        legacy_scorer_url=lambda: None,
    )

    assert engine == RESOLUTION_ENGINE_HUMAN_REVIEW


def test_fs_undecided_pairs_are_judged_under_manual_review_mode(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _no_m3(monkeypatch)
    _fs_decides_nothing(monkeypatch)
    judged = _judge_says_distinct(monkeypatch)
    contract = _contract(project, _fs_block(undecided_pairs="human_review"))
    db_session.add_all([*_entities(project), contract])
    db_session.commit()

    result = _run(db_session, project, contract)

    assert len(judged) == 1 and len(judged[0]) == 1
    assert result.run.engine == RESOLUTION_ENGINE_LLM_JUDGE
    assert result.run.counts["review"] == 0
    (candidate,) = list(result.candidates)
    assert candidate.action == RESOLUTION_CANDIDATE_CANNOT_LINK
    assert candidate.evidence["scoring_backend"] == RESOLUTION_ENGINE_LLM_JUDGE
    assert candidate.evidence["judge_model"] == "gpt-6-luna"


def test_without_an_adjudicator_undecided_pairs_fall_back_to_review(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _no_m3(monkeypatch)
    _fs_decides_nothing(monkeypatch)
    monkeypatch.setattr(resolution_runs, "adjudicator_available", lambda _session: False)
    # The real judge entry point answers None when no chat agent is configured.
    monkeypatch.setattr(resolution_candidates, "run_llm_judge_pair_scores", lambda *_a, **_k: None)
    contract = _contract(project, _fs_block())
    db_session.add_all([*_entities(project), contract])
    db_session.commit()

    result = _run(db_session, project, contract)

    assert result.run.counts["review"] == 1
    assert result.run.counts["auto_merge"] == 0
    (candidate,) = list(result.candidates)
    assert candidate.action == RESOLUTION_CANDIDATE_REVIEW
    assert candidate.evidence["outcome"] == INSUFFICIENT_CONTEXT
    assert candidate.evidence["scoring_backend"] == RESOLUTION_ENGINE_HUMAN_REVIEW


def test_an_invalid_fs_block_fails_the_preflight(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _no_m3(monkeypatch)
    contract = _contract(project, _fs_block(decisions="maybe"))
    db_session.add_all([*_entities(project), contract])
    db_session.commit()

    with pytest.raises(ir.InvalidResolutionContractError, match="decisions"):
        _run(db_session, project, contract)
