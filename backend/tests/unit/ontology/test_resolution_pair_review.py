"""``metadata_json.pair_review = "all"``: blocking finds candidates, people decide.

No model scores any pair, the binary Fellegi-Sunter lane included, so nothing
merges or cannot-links by itself. Agents may set it for exactly that reason.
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
    RESOLUTION_CANDIDATE_REVIEW,
    EntityResolutionContract,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.candidates.pair_review import (
    reviews_every_pair,
)
from backend.modules.ontology.identity_resolution.candidates.probabilistic_fs import (
    BinaryFSConfig,
)
from backend.modules.ontology.identity_resolution.candidates.scoring_backends import (
    RESOLUTION_ENGINE_HUMAN_REVIEW,
    RESOLUTION_ENGINE_PROBABILISTIC_FS,
    PairResolutionResult,
)
from backend.modules.ontology.identity_resolution.outcomes import (
    INSUFFICIENT_CONTEXT,
    SAME_ENTITY,
    PairResolution,
)

pytestmark = pytest.mark.unit

_FS_BLOCK = {
    "enabled": True,
    "acknowledged_binary_entity_type": True,
    "comparisons": [{"field": "canonical_name"}],
}


class TestSetting:
    def test_absent_means_models_adjudicate(self) -> None:
        assert not reviews_every_pair({})
        assert not reviews_every_pair(None)

    def test_all_is_read(self) -> None:
        assert reviews_every_pair({"pair_review": "all"})

    def test_a_typo_is_refused_rather_than_ignored(self) -> None:
        with pytest.raises(ValueError, match="pair_review"):
            reviews_every_pair({"pair_review": "everything"})


def _contract(project: Project, metadata: dict[str, object]) -> EntityResolutionContract:
    return EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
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
        metadata_json=metadata,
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


def _forbid_every_scorer(monkeypatch: pytest.MonkeyPatch) -> None:
    def _forbidden(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("a review-every-pair contract must not score any pair")

    monkeypatch.setattr(resolution_runs, "learned_scorer_remote_url", lambda: None)
    monkeypatch.setattr(resolution_runs, "adjudicator_available", lambda _session: False)
    monkeypatch.setattr(resolution_candidates, "learned_scorer_remote_url", lambda: None)
    monkeypatch.setattr(resolution_candidates, "run_learned_pair_scores", _forbidden)
    monkeypatch.setattr(resolution_candidates, "run_llm_judge_pair_scores", _forbidden)
    monkeypatch.setattr(adjudication, "run_binary_fs_pair_scores", _forbidden)


def _run(session: Session, project: Project, contract: EntityResolutionContract):
    return ir.run_contract_resolution(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
    )


@pytest.mark.parametrize(
    "metadata",
    [{"pair_review": "all"}, {"pair_review": "all", "binary_fs_scorer": _FS_BLOCK}],
    ids=["alone", "overrides_fs"],
)
def test_every_candidate_lands_in_review_and_nothing_scores(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    metadata: dict[str, object],
) -> None:
    _forbid_every_scorer(monkeypatch)
    contract = _contract(project, metadata)
    db_session.add_all([*_entities(project), contract])
    db_session.commit()

    result = _run(db_session, project, contract)

    assert result.run.engine == RESOLUTION_ENGINE_HUMAN_REVIEW
    assert result.run.counts["review"] == 1
    assert result.run.counts["auto_merge"] == 0
    assert result.run.counts["cannot_link"] == 0
    (candidate,) = list(result.candidates)
    assert candidate.action == RESOLUTION_CANDIDATE_REVIEW
    assert candidate.evidence["outcome"] == INSUFFICIENT_CONTEXT
    assert candidate.evidence["scoring_backend"] == RESOLUTION_ENGINE_HUMAN_REVIEW


def test_an_invalid_setting_fails_the_preflight(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _forbid_every_scorer(monkeypatch)
    contract = _contract(project, {"pair_review": "some"})
    db_session.add_all([*_entities(project), contract])
    db_session.commit()

    with pytest.raises(ir.InvalidResolutionContractError, match="pair_review"):
        _run(db_session, project, contract)


class TestFellegiSunterProposals:
    """``binary_fs_scorer.decisions = "propose"``: FS only orders the queue."""

    _BLOCK = {
        "enabled": True,
        "decisions": "propose",
        "comparisons": [{"field": "canonical_name"}],
    }

    def test_propose_needs_no_binary_acknowledgement(self) -> None:
        config = BinaryFSConfig.from_contract_metadata({"binary_fs_scorer": self._BLOCK})

        assert config.proposes_only
        assert not config.acknowledged_binary_entity_type

    def test_apply_still_needs_the_acknowledgement(self) -> None:
        with pytest.raises(ValueError, match="acknowledged_binary_entity_type"):
            BinaryFSConfig.from_contract_metadata(
                {"binary_fs_scorer": {**self._BLOCK, "decisions": "apply"}}
            )

    def test_unknown_decisions_value_is_refused(self) -> None:
        with pytest.raises(ValueError, match="decisions"):
            BinaryFSConfig.from_contract_metadata(
                {"binary_fs_scorer": {**self._BLOCK, "decisions": "merge"}}
            )

    def test_agent_may_enable_proposals_but_not_applied_verdicts(self) -> None:
        from backend.core.agent.ontology_workspace.resolution_contract_actions import (
            _agent_metadata_json,
        )

        proposing = {"binary_fs_scorer": dict(self._BLOCK)}
        assert _agent_metadata_json(proposing) == proposing
        with pytest.raises(ir.InvalidResolutionContractError, match="binary_fs_scorer"):
            _agent_metadata_json({"binary_fs_scorer": {**self._BLOCK, "decisions": "apply"}})

    def test_a_confident_fs_match_becomes_a_review_item_carrying_its_lean(
        self,
        db_session: Session,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _forbid_every_scorer(monkeypatch)
        monkeypatch.setattr(
            adjudication,
            "run_binary_fs_pair_scores",
            lambda *, pair_keys, **_kwargs: PairResolutionResult(
                outcomes={
                    key: PairResolution(SAME_ENTITY, 0.999, "names agree") for key in pair_keys
                },
                scoring_backend=RESOLUTION_ENGINE_PROBABILISTIC_FS,
            ),
        )
        contract = _contract(project, {"binary_fs_scorer": dict(self._BLOCK)})
        db_session.add_all([*_entities(project), contract])
        db_session.commit()

        result = _run(db_session, project, contract)

        assert result.run.counts["auto_merge"] == 0
        assert result.run.counts["review"] == 1
        (candidate,) = list(result.candidates)
        assert candidate.action == RESOLUTION_CANDIDATE_REVIEW
        assert candidate.evidence["scoring_backend"] == RESOLUTION_ENGINE_PROBABILISTIC_FS
        assert "binary FS proposes same_entity" in str(candidate.evidence)
