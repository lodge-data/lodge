"""A stale machine FS rejection is reconsidered once, cheaply; a human one never is.

Binary Fellegi-Sunter revision 5 rejected typo-level name variants on the same
team as distinct at confidence 1.0, and later runs treated those rejections as
terminal forever. A run with M3 or the LLM judge now re-scores a rejection an
earlier FS revision made with the current FS first. A DISTINCT the current FS
still reaches is re-stamped with the current revision and stays rejected, with
no model call. Only a pair the current FS would defer or merge goes to the
adjudicator, once. Operator rejections stay final.

Blocking is not what brings such a pair back: a run with an adjudicator reads
every stale rejection between two live entities directly, so a pair the current
blocking would never produce is re-examined too.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
import backend.modules.ontology.identity_resolution.candidates.candidates as resolution_candidates
import backend.modules.ontology.identity_resolution.runs.runs as resolution_runs
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.models.knowledge.identity_resolution import (
    REVIEW_MODE_MANUAL,
    EntityResolutionContract,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.candidates.probabilistic_fs import (
    BINARY_FS_REVISION_METADATA_KEY,
    BINARY_FS_SCORER_REVISION,
)
from backend.modules.ontology.identity_resolution.candidates.scoring_backends import (
    RESOLUTION_ENGINE_LLM_JUDGE,
    RESOLUTION_ENGINE_PROBABILISTIC_FS,
    PairResolutionResult,
)
from backend.modules.ontology.identity_resolution.candidates.stale_fs_rejection_lane import (
    live_stale_fs_rejection_count,
    stale_fs_rejection_shard_pairs,
)
from backend.modules.ontology.identity_resolution.outcomes import (
    DISTINCT,
    SAME_ENTITY,
    PairResolution,
)
from backend.modules.ontology.identity_resolution.type_scope import candidate_type_scope
from backend.tests.unit.ontology.resolution_terminal_decision_helpers import (
    make_rejection,
    make_run,
)

pytestmark = pytest.mark.unit

TYPO_PAIR = ("Theo Varniger", "Theo Varninger")
DIFFERENT_PAIR = ("Marin Delacor", "Maki Delacor")


def _contract(
    session: Session, project: Project, *, name_trigram_threshold: float = 0.3
) -> EntityResolutionContract:
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        version=1,
        enabled=True,
        strategy="probabilistic_auto",
        review_mode=REVIEW_MODE_MANUAL,
        auto_apply_confidence=0.0,
        # A roster contract that lets a confident verdict merge two people.
        cluster_validation_policy={"person_probabilistic_auto_merge": True},
        hard_identifier_namespaces=[],
        cannot_link_rules=[],
        weak_identifier_namespaces=[],
        splink_blocking_config={
            "allow_sql_only_blocking": True,
            "blocking_rules": ["name_trigram"],
            "name_trigram_threshold": name_trigram_threshold,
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
        metadata_json={
            "binary_fs_scorer": {
                "enabled": True,
                "acknowledged_binary_entity_type": True,
                "comparisons": [
                    {
                        "field": "canonical_name",
                        "required": True,
                        "distinct_on_mismatch": True,
                        "split_on_punctuation": True,
                    },
                    {"field": "team"},
                ],
            }
        },
    )
    session.add(contract)
    session.commit()
    return contract


def _pair(session: Session, project: Project, names: tuple[str, str]) -> str:
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name=name,
            aliases=[],
            properties={"team": "Wisconsin"},
            mention_count=1,
        )
        for name in names
    ]
    session.add_all(entities)
    session.commit()
    left, right = sorted(str(entity.id) for entity in entities)
    return f"{left}:{right}"


def _machine_fs_rejection(
    session: Session,
    project: Project,
    contract: EntityResolutionContract,
    pair_key: str,
    *,
    revision: int | None,
) -> EntityResolutionDecision:
    run = make_run(session, project, contract)
    metadata: dict[str, object] = {
        "outcome": DISTINCT,
        "scoring_backend": RESOLUTION_ENGINE_PROBABILISTIC_FS,
    }
    if revision is not None:
        metadata[BINARY_FS_REVISION_METADATA_KEY] = revision
    source_id, candidate_id = (uuid.UUID(part) for part in pair_key.split(":"))
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=contract.entity_type_name,
        pair_key=pair_key,
        source_entity_id=source_id,
        candidate_entity_id=candidate_id,
        source_kind="binary_fs_reject",
        evidence_label="distinct",
        evidence_value="Fellegi-Sunter",
        status="rejected",
        protected=False,
        resolution_run_id=run.id,
        predicted_outcome=DISTINCT,
        predicted_confidence=1.0,
        prediction_metadata=metadata,
        resolution_disposition="auto_applied",
    )
    session.add(decision)
    session.commit()
    return decision


class _Judge:
    """The LLM judge, recording every pair it is asked about; M3 is not served."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, outcome: str | None) -> None:
        self.judged: list[str] = []
        self._outcome = outcome
        monkeypatch.setattr(resolution_runs, "learned_scorer_remote_url", lambda: None)
        monkeypatch.setattr(resolution_candidates, "learned_scorer_remote_url", lambda: None)
        monkeypatch.setattr(
            resolution_runs, "adjudicator_available", lambda _session: outcome is not None
        )
        monkeypatch.setattr(
            resolution_candidates,
            "run_llm_judge_pair_scores",
            self._judge if outcome is not None else (lambda *_a, **_k: None),
        )

    def _judge(self, _session: Session, *, pair_keys: set[str], **_kwargs: object):
        self.judged.extend(sorted(pair_keys))
        assert self._outcome is not None
        return PairResolutionResult(
            outcomes={
                key: PairResolution(self._outcome, 0.99, "judge", "gpt-6-luna") for key in pair_keys
            },
            scoring_backend=RESOLUTION_ENGINE_LLM_JUDGE,
        )


def _run(session: Session, project: Project, contract: EntityResolutionContract):
    return ir.run_contract_resolution(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
    )


def _decision(session: Session, decision_id: uuid.UUID) -> EntityResolutionDecision:
    session.expire_all()
    row = session.get(EntityResolutionDecision, decision_id)
    assert row is not None
    return row


def _scored_pairs(result) -> set[str]:
    return {candidate.pair_key for candidate in result.candidates}


def test_a_stale_rejection_the_current_fs_still_reaches_is_restamped_without_a_model(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    contract = _contract(db_session, project)
    pair_key = _pair(db_session, project, DIFFERENT_PAIR)
    prior = _machine_fs_rejection(db_session, project, contract, pair_key, revision=None)
    judge = _Judge(monkeypatch, outcome=SAME_ENTITY)

    first = _run(db_session, project, contract)
    restamped = _decision(db_session, prior.id)
    second = _run(db_session, project, contract)

    assert judge.judged == []
    assert pair_key in _scored_pairs(first)
    assert restamped.status == "rejected"
    assert restamped.prediction_metadata["scoring_backend"] == RESOLUTION_ENGINE_PROBABILISTIC_FS
    assert (
        restamped.prediction_metadata[BINARY_FS_REVISION_METADATA_KEY] == BINARY_FS_SCORER_REVISION
    )
    assert pair_key not in _scored_pairs(second)


def test_a_stale_typo_rejection_goes_to_the_judge_once_and_merges(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    contract = _contract(db_session, project)
    pair_key = _pair(db_session, project, TYPO_PAIR)
    prior = _machine_fs_rejection(db_session, project, contract, pair_key, revision=5)
    judge = _Judge(monkeypatch, outcome=SAME_ENTITY)

    result = _run(db_session, project, contract)
    rejudged = _decision(db_session, prior.id)
    _run(db_session, project, contract)

    assert judge.judged == [pair_key]
    assert result.run.counts["auto_merge"] == 1
    assert rejudged.status == "accepted"
    assert rejudged.prediction_metadata["scoring_backend"] == RESOLUTION_ENGINE_LLM_JUDGE
    assert rejudged.prediction_metadata["judge_model"] == "gpt-6-luna"


def test_a_typo_pair_the_judge_rejects_is_not_judged_again(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    contract = _contract(db_session, project)
    pair_key = _pair(db_session, project, TYPO_PAIR)
    prior = _machine_fs_rejection(db_session, project, contract, pair_key, revision=4)
    judge = _Judge(monkeypatch, outcome=DISTINCT)

    _run(db_session, project, contract)
    second = _run(db_session, project, contract)

    assert judge.judged == [pair_key]
    assert pair_key not in _scored_pairs(second)
    rejudged = _decision(db_session, prior.id)
    assert rejudged.status == "rejected"
    assert rejudged.prediction_metadata["scoring_backend"] == RESOLUTION_ENGINE_LLM_JUDGE


def test_only_a_still_distinct_verdict_stands_for_a_stale_rejection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from backend.modules.ontology.identity_resolution.decisions import stale_fs_rejections

    monkeypatch.setattr(
        stale_fs_rejections,
        "stale_fs_rejection_pair_keys",
        lambda _session, **_kwargs: {"stale:distinct", "stale:merge", "stale:deferred"},
    )
    outcomes = {
        "stale:distinct": PairResolution(DISTINCT, 1.0),
        "stale:merge": PairResolution(SAME_ENTITY, 0.999),
        "fresh:merge": PairResolution(SAME_ENTITY, 0.999),
    }
    contract = SimpleNamespace(tenant_id=None, project_id=uuid.uuid4(), entity_type_name="person")

    kept = stale_fs_rejections.restamp_or_release_stale_fs_rejections(
        object(), contract=contract, outcomes=outcomes, pair_keys=set(outcomes) | {"stale:deferred"}
    )

    assert set(kept) == {"stale:distinct", "fresh:merge"}


def test_a_human_rejection_is_never_rescored(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    contract = _contract(db_session, project)
    pair_key = _pair(db_session, project, TYPO_PAIR)
    run = make_run(db_session, project, contract)
    human = make_rejection(db_session, project, run, automated=False, pair_key=pair_key)
    # A reviewer who rejected an FS proposal leaves the lane's prediction on the row.
    human.prediction_metadata = {"scoring_backend": RESOLUTION_ENGINE_PROBABILISTIC_FS}
    db_session.add(human)
    db_session.commit()
    judge = _Judge(monkeypatch, outcome=SAME_ENTITY)

    result = _run(db_session, project, contract)

    assert judge.judged == []
    assert pair_key not in _scored_pairs(result)
    assert _decision(db_session, human.id).status == "rejected"


def test_a_current_revision_fs_rejection_stays_terminal(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    contract = _contract(db_session, project)
    pair_key = _pair(db_session, project, TYPO_PAIR)
    _machine_fs_rejection(
        db_session, project, contract, pair_key, revision=BINARY_FS_SCORER_REVISION
    )
    judge = _Judge(monkeypatch, outcome=SAME_ENTITY)

    result = _run(db_session, project, contract)

    assert judge.judged == []
    assert pair_key not in _scored_pairs(result)


def test_without_an_adjudicator_a_stale_fs_rejection_stands(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    contract = _contract(db_session, project)
    pair_key = _pair(db_session, project, TYPO_PAIR)
    prior = _machine_fs_rejection(db_session, project, contract, pair_key, revision=None)
    _Judge(monkeypatch, outcome=None)

    result = _run(db_session, project, contract)

    assert pair_key not in _scored_pairs(result)
    assert result.run.counts["review"] == 0
    assert _decision(db_session, prior.id).status == "rejected"


def test_a_stale_rejection_blocking_no_longer_finds_still_goes_to_the_judge(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # At 0.99 the trigram lane pairs no two different names, so only the
    # stale-rejection lane can offer this pair.
    contract = _contract(db_session, project, name_trigram_threshold=0.99)
    pair_key = _pair(db_session, project, TYPO_PAIR)
    prior = _machine_fs_rejection(db_session, project, contract, pair_key, revision=5)
    judge = _Judge(monkeypatch, outcome=SAME_ENTITY)

    result = _run(db_session, project, contract)
    rejudged = _decision(db_session, prior.id)
    second = _run(db_session, project, contract)

    assert judge.judged == [pair_key]
    assert result.run.counts["auto_merge"] == 1
    assert rejudged.status == "accepted"
    assert rejudged.prediction_metadata["scoring_backend"] == RESOLUTION_ENGINE_LLM_JUDGE
    assert pair_key not in _scored_pairs(second)


def test_a_stale_rejection_still_distinct_is_restamped_when_blocking_misses_it(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    contract = _contract(db_session, project, name_trigram_threshold=0.99)
    pair_key = _pair(db_session, project, DIFFERENT_PAIR)
    prior = _machine_fs_rejection(db_session, project, contract, pair_key, revision=None)
    judge = _Judge(monkeypatch, outcome=SAME_ENTITY)

    _run(db_session, project, contract)
    restamped = _decision(db_session, prior.id)

    assert judge.judged == []
    assert restamped.status == "rejected"
    assert (
        restamped.prediction_metadata[BINARY_FS_REVISION_METADATA_KEY] == BINARY_FS_SCORER_REVISION
    )


def test_a_stale_rejection_whose_entity_was_merged_away_is_not_offered(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:

    contract = _contract(db_session, project, name_trigram_threshold=0.99)
    pair_key = _pair(db_session, project, TYPO_PAIR)
    prior = _machine_fs_rejection(db_session, project, contract, pair_key, revision=5)
    retired = db_session.get(Entity, uuid.UUID(pair_key.split(":")[1]))
    assert retired is not None
    retired.archived_at = utcnow()
    db_session.add(retired)
    db_session.commit()
    judge = _Judge(monkeypatch, outcome=SAME_ENTITY)
    scope = candidate_type_scope(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_type="person"
    )

    _run(db_session, project, contract)

    assert judge.judged == []
    assert _decision(db_session, prior.id).status == "rejected"
    assert (
        live_stale_fs_rejection_count(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="person",
            scope=scope,
        )
        == 0
    )


def test_the_live_stale_count_spans_shards_without_overlap(
    db_session: Session,
    project: Project,
) -> None:

    contract = _contract(db_session, project)
    pair_keys = {
        _pair(db_session, project, (f"Player {index}a", f"Player {index}b")) for index in range(6)
    }
    for pair_key in pair_keys:
        _machine_fs_rejection(db_session, project, contract, pair_key, revision=None)
    scope = candidate_type_scope(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_type="person"
    )
    shards = [
        stale_fs_rejection_shard_pairs(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="person",
            scope=scope,
            shard_count=3,
            shard_index=index,
        ).pair_keys
        for index in range(3)
    ]

    assert (
        live_stale_fs_rejection_count(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="person",
            scope=scope,
        )
        == 6
    )
    assert sorted(key for shard in shards for key in shard) == sorted(pair_keys)
