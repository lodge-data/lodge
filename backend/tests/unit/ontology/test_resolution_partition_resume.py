"""Crash/restart coverage for candidate-partition checkpoints."""

from __future__ import annotations

import copy
from collections import Counter
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_AUTO_MERGE,
    EntityResolutionCandidate,
)
from backend.modules.ontology.identity_resolution.candidates import (
    blocking_lanes,
)
from backend.modules.ontology.identity_resolution.candidates import (
    probabilistic_orchestration as orchestration,
)
from backend.modules.ontology.identity_resolution.candidates.blocking import (
    BlockedCandidatePairsResult,
)
from backend.modules.ontology.identity_resolution.candidates.probabilistic_orchestration import (
    probabilistic_candidates_from_db,
)
from backend.modules.ontology.identity_resolution.candidates.source_contract_policy import (
    CandidateSourceContractPolicy,
)

pytestmark = pytest.mark.unit


class _MemoryCheckpointStore:
    def __init__(self, run_id: UUID) -> None:
        self.run_id = run_id
        self.payloads: dict[tuple[str, str], dict] = {}

    def load(self, *, kind: str, input_digest: str):
        return copy.deepcopy(self.payloads.get((kind, input_digest)))

    def save(self, *, kind: str, input_digest: str, payload: dict, **_kwargs) -> None:
        self.payloads[(kind, input_digest)] = copy.deepcopy(payload)


class _FakeSession:
    def __contains__(self, _candidate: object) -> bool:
        return False

    def execute(self, *_args, **_kwargs) -> list:
        return []


def _source_policy() -> CandidateSourceContractPolicy:
    return CandidateSourceContractPolicy(
        blocking_namespaces=set(),
        hard_namespaces=set(),
        weak_namespaces=set(),
        concrete_roles={},
        concrete_source_asset_conflicts={},
        concrete_strategies={},
        blocking_property_rules=[],
        concrete_property_rules={},
    )


def _pair() -> str:
    return f"{uuid4()}:{uuid4()}"


def _run(*, project_id: UUID, run_id: UUID) -> SimpleNamespace:
    return SimpleNamespace(
        id=run_id,
        tenant_id=None,
        project_id=project_id,
        metadata_json={"evaluation_graph_revision_id": str(uuid4())},
    )


def _contract(contract_id: UUID) -> SimpleNamespace:
    return SimpleNamespace(
        id=contract_id,
        version=4,
        entity_type_name="*",
        splink_blocking_config={
            "allow_sql_only_blocking": True,
            "blocking_rules": ["embedding_ann"],
            "blocking_shards": 2,
            "embedding_shards": 1,
            "max_candidate_pairs": 100,
        },
        candidate_storage_policy={},
    )


def _fake_score(*_args, **kwargs) -> None:
    run = kwargs["run"]
    contract = kwargs["contract"]
    state = kwargs["state"]
    pair_actions = kwargs["pair_actions"]
    keys = kwargs["batch_pair_keys"]
    for pair_key in keys:
        left, right = (UUID(part) for part in pair_key.split(":"))
        state.candidates.append(
            EntityResolutionCandidate(
                tenant_id=run.tenant_id,
                project_id=run.project_id,
                run_id=run.id,
                contract_id=contract.id,
                contract_version=contract.version,
                entity_type_name=contract.entity_type_name,
                pair_key=pair_key,
                source_entity_id=left,
                candidate_entity_id=right,
                source_kind="learned_auto",
                score=0.99,
                action=RESOLUTION_CANDIDATE_AUTO_MERGE,
                explanation="same entity",
                evidence={"outcome": "same_entity"},
            )
        )
        pair_actions[pair_key] = RESOLUTION_CANDIDATE_AUTO_MERGE
    state.action_totals.update({RESOLUTION_CANDIDATE_AUTO_MERGE: len(keys)})
    state.outcome_totals.update({"same_entity": len(keys)})
    state.source_kind_totals.update({"learned_auto": len(keys)})
    state.scoreable_pairs += len(keys)
    state.entities_loaded += len(keys) * 2
    state.scoring_backend = "learned_cross_encoder"


def test_retry_restores_completed_sql_shards_before_ann(monkeypatch) -> None:
    scope = SimpleNamespace(all_world=True, comparable=(), excluded_non_world=())
    monkeypatch.setattr(orchestration, "candidate_type_scope", lambda *_a, **_k: scope)
    monkeypatch.setattr(blocking_lanes, "estimate_blocked_pair_upper_bound", lambda *_a, **_k: 4)
    monkeypatch.setattr(orchestration, "_active_entity_count_for_scope", lambda *_a, **_k: 1)
    sql_pairs = [_pair(), _pair()]
    sql_calls: list[int] = []

    def sql_shard(*_args, **kwargs) -> BlockedCandidatePairsResult:
        index = kwargs["shard_index"]
        sql_calls.append(index)
        return BlockedCandidatePairsResult(
            pair_keys=[sql_pairs[index]],
            entity_ids=set(),
            stats={"candidate_pairs": 1, "candidate_pairs_truncated": False},
        )

    monkeypatch.setattr(blocking_lanes, "_blocked_candidate_pairs_from_db", sql_shard)
    monkeypatch.setattr(
        blocking_lanes,
        "_embedding_candidate_result",
        lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("worker died before ANN")),
    )
    project_id = uuid4()
    root_run_id = uuid4()
    contract_id = uuid4()
    evaluation_revision_id = uuid4()
    store = _MemoryCheckpointStore(root_run_id)
    first_run = _run(project_id=project_id, run_id=uuid4())
    first_run.metadata_json["evaluation_graph_revision_id"] = str(evaluation_revision_id)

    with pytest.raises(RuntimeError, match="worker died"):
        probabilistic_candidates_from_db(
            _FakeSession(),
            run=first_run,
            contract=_contract(contract_id),
            pair_actions={},
            score_and_classify_pairs=_fake_score,
            source_policy=_source_policy(),
            checkpoint_store=store,
        )

    assert sql_calls == [0, 1]
    assert Counter(kind for kind, _digest in store.payloads) == {
        "candidate_input_v1": 2,
        "candidate_partition_v1": 2,
    }

    def unexpected_sql(*_args, **_kwargs):
        raise AssertionError("completed SQL shards must load from checkpoints")

    monkeypatch.setattr(blocking_lanes, "_blocked_candidate_pairs_from_db", unexpected_sql)
    ann_pair = _pair()
    excluded_at_ann: list[set[str]] = []

    def embedding(*_args, **kwargs) -> BlockedCandidatePairsResult:
        excluded_at_ann.append(set(kwargs["excluded_pair_keys"]))
        return BlockedCandidatePairsResult(
            pair_keys=[sql_pairs[0], ann_pair],
            entity_ids=set(),
            stats={
                "candidate_pairs": 2,
                "candidate_pairs_returned": 2,
                "candidate_pairs_truncated": False,
                "saturated_entities": 0,
            },
        )

    monkeypatch.setattr(blocking_lanes, "_embedding_candidate_result", embedding)
    second_run = _run(project_id=project_id, run_id=uuid4())
    second_run.metadata_json["evaluation_graph_revision_id"] = str(evaluation_revision_id)
    result = probabilistic_candidates_from_db(
        _FakeSession(),
        run=second_run,
        contract=_contract(contract_id),
        pair_actions={},
        score_and_classify_pairs=_fake_score,
        source_policy=_source_policy(),
        checkpoint_store=store,
    )

    assert excluded_at_ann == [set(sql_pairs)]
    assert [candidate.pair_key for candidate in result.candidates] == [*sql_pairs, ann_pair]
    assert all(candidate.run_id == second_run.id for candidate in result.candidates)
    assert result.stats["candidate_pairs"] == 3
    assert result.stats["auto_merge"] == 3
    assert result.stats["outcome_counts"] == {"same_entity": 3}
    assert result.stats["candidate_entities_loaded"] == 6
    assert Counter(kind for kind, _digest in store.payloads) == {
        "candidate_input_v1": 3,
        "candidate_partition_v1": 3,
    }


def test_terminal_pair_actions_never_reenter_scorer(monkeypatch) -> None:
    scope = SimpleNamespace(all_world=True, comparable=(), excluded_non_world=())
    monkeypatch.setattr(orchestration, "candidate_type_scope", lambda *_a, **_k: scope)
    monkeypatch.setattr(blocking_lanes, "estimate_blocked_pair_upper_bound", lambda *_a, **_k: 2)
    monkeypatch.setattr(orchestration, "_active_entity_count_for_scope", lambda *_a, **_k: 1)
    terminal_pair = _pair()
    fresh_pair = _pair()
    monkeypatch.setattr(
        blocking_lanes,
        "_blocked_candidate_pairs_from_db",
        lambda *_a, **_k: BlockedCandidatePairsResult(
            pair_keys=[terminal_pair, fresh_pair],
            entity_ids=set(),
            stats={"candidate_pairs": 2, "candidate_pairs_truncated": False},
        ),
    )
    monkeypatch.setattr(
        blocking_lanes,
        "_embedding_candidate_result",
        lambda *_a, **_k: BlockedCandidatePairsResult(
            pair_keys=[terminal_pair, fresh_pair],
            entity_ids=set(),
            stats={
                "candidate_pairs": 2,
                "candidate_pairs_returned": 2,
                "candidate_pairs_truncated": False,
                "saturated_entities": 0,
            },
        ),
    )
    scored: list[str] = []

    def record_score(*args, **kwargs) -> None:
        scored.extend(kwargs["batch_pair_keys"])
        _fake_score(*args, **kwargs)

    project_id = uuid4()
    run = _run(project_id=project_id, run_id=uuid4())
    contract = _contract(uuid4())
    contract.splink_blocking_config["blocking_shards"] = 1
    pair_actions: dict[str, str] = {}
    result = probabilistic_candidates_from_db(
        _FakeSession(),
        run=run,
        contract=contract,
        pair_actions=pair_actions,
        score_and_classify_pairs=record_score,
        source_policy=_source_policy(),
        terminal_pair_key_loader=lambda *_a, pair_keys, **_k: {terminal_pair} & pair_keys,
    )

    assert scored == [fresh_pair]
    assert [candidate.pair_key for candidate in result.candidates] == [fresh_pair]
    assert terminal_pair not in pair_actions
