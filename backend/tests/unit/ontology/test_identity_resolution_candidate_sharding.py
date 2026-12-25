"""Bounded-memory contracts for probabilistic candidate orchestration."""

from __future__ import annotations

from collections.abc import Collection
from types import SimpleNamespace
from uuid import NAMESPACE_DNS, uuid4, uuid5

import pytest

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
    MAX_AUTO_BLOCKING_SHARDS,
    embedding_shard_count,
    probabilistic_candidates_from_db,
)
from backend.modules.ontology.identity_resolution.candidates.source_contract_policy import (
    CandidateSourceContractPolicy,
)

pytestmark = pytest.mark.unit


def _pair(left: str, right: str) -> str:
    return f"{uuid5(NAMESPACE_DNS, left)}:{uuid5(NAMESPACE_DNS, right)}"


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


def _contract(settings: dict[str, object]) -> SimpleNamespace:
    settings = {"allow_sql_only_blocking": True, **settings}
    return SimpleNamespace(
        id=uuid4(),
        version=1,
        entity_type_name="*",
        splink_blocking_config=settings,
        candidate_storage_policy={},
    )


def _empty_sql_result(*_args, **_kwargs) -> BlockedCandidatePairsResult:
    return BlockedCandidatePairsResult(pair_keys=[], entity_ids=set(), stats={})


def test_embedding_shards_cover_loaded_neighbors_and_reservoir_growth() -> None:
    assert embedding_shard_count({}, source_count=100_000) == 10
    assert embedding_shard_count({}, source_count=250_000) == 25
    assert embedding_shard_count({}, source_count=1_000_000) == 100
    settings = {"embedding_top_k": 50, "embedding_frontier_k": 3}
    assert embedding_shard_count(settings, source_count=5_000) == 3
    assert embedding_shard_count(settings, source_count=5_000, safety_cap_multiplier=4) == 10
    assert embedding_shard_count(settings, source_count=5_000, safety_cap_multiplier=16) == 40
    assert embedding_shard_count({**settings, "embedding_shards": 1}, source_count=5_000) == 3
    assert embedding_shard_count({**settings, "embedding_shards": 8}, source_count=5_000) == 8
    assert embedding_shard_count({}, source_count=0) == 1
    assert (
        embedding_shard_count({"embedding_shards": 999}, source_count=1) == MAX_AUTO_BLOCKING_SHARDS
    )


@pytest.mark.parametrize(
    ("multiplier", "expected_shards", "expected_saturated"), [(1, 3, 6), (16, 40, 820)]
)
@pytest.mark.parametrize("resuming", [False, True])
def test_embedding_sources_are_sharded_scored_and_aggregated(
    monkeypatch, multiplier, expected_shards, expected_saturated, resuming
) -> None:
    scope = SimpleNamespace(
        all_world=True,
        comparable=(),
        excluded_non_world=(),
        is_empty=False,
    )
    monkeypatch.setattr(orchestration, "candidate_type_scope", lambda *_args, **_kwargs: scope)
    monkeypatch.setattr(
        blocking_lanes, "estimate_blocked_pair_upper_bound", lambda *_args, **_kwargs: 0
    )
    monkeypatch.setattr(blocking_lanes, "_blocked_candidate_pairs_from_db", _empty_sql_result)
    count_calls: list[object] = []

    def _active_count(*_args, **kwargs) -> int:
        count_calls.append(kwargs["scope"])
        return 50_000

    monkeypatch.setattr(orchestration, "_active_entity_count_for_scope", _active_count)
    shard_pairs = {
        0: [_pair("a", "b"), _pair("c", "d"), _pair("e", "f")],
        1: [_pair("e", "f"), _pair("g", "h")],
        2: [],
    }
    embedding_calls: list[tuple[int, int]] = []
    excluded_pair_collections: list[Collection[str]] = []

    def _embedding(*_args, **kwargs) -> BlockedCandidatePairsResult:
        shard_count = kwargs["shard_count"]
        shard_index = kwargs["shard_index"]
        embedding_calls.append((shard_count, shard_index))
        excluded_pair_collections.append(kwargs["excluded_pair_keys"])
        pairs = shard_pairs.get(shard_index, [])
        return BlockedCandidatePairsResult(
            pair_keys=pairs,
            entity_ids=set(),
            stats={
                "source": "embedding_ann_candidate_pairs",
                "embedding_model_version": "encoder-v2",
                "embedding_shard_count": shard_count,
                "embedding_shard_index": shard_index,
                "embedding_ann_cache_hit": shard_index < 2,
                "candidate_pairs": len(pairs),
                "candidate_pairs_returned": len(pairs),
                "candidate_pairs_truncated": False,
                "saturated_entities": shard_index + 1,
                "ann_total_entities": 50_000,
                "ann_embedded_entities": 49_000,
            },
        )

    monkeypatch.setattr(blocking_lanes, "_embedding_candidate_result", _embedding)
    scored_batches: list[list[str]] = []

    pair_actions = {_pair("already", "classified"): "review"}
    result = probabilistic_candidates_from_db(
        object(),
        run=SimpleNamespace(tenant_id=None, project_id=uuid4()),
        contract=_contract(
            {
                "blocking_rules": ["embedding_ann"],
                # Pinned so this test asserts the shard fan-out itself rather
                # than inheriting whatever the frontier default happens to be.
                "embedding_frontier_k": 5,
                "embedding_top_k": 5,
                "embedding_model_version": "encoder-v2",
                "max_candidate_pairs": 2,
            }
        ),
        pair_actions=pair_actions,
        embedding_safety_cap_multiplier=multiplier,
        embedding_frontier_entity_ids={uuid4()} if resuming else None,
        score_and_classify_pairs=lambda *_args, **kwargs: scored_batches.append(
            kwargs["batch_pair_keys"]
        ),
        source_policy=_source_policy(),
    )

    assert count_calls == [scope]
    assert embedding_calls == [(expected_shards, i) for i in range(expected_shards)]
    assert all(not isinstance(keys, set) for keys in excluded_pair_collections)
    assert all(_pair("already", "classified") in keys for keys in excluded_pair_collections)
    assert scored_batches == [
        [_pair("a", "b"), _pair("c", "d")],
        [_pair("e", "f")],
        [_pair("g", "h")],
    ]
    assert all(len(batch) <= 2 for batch in scored_batches)
    assert result.stats["embedding_pairs_added"] == 4
    assert result.stats["embedding_candidate_pairs"] == 5
    assert result.stats["embedding_shard_count"] == expected_shards
    assert result.stats["embedding_shards_truncated"] == 0
    assert result.stats["embedding_ann_total_entities"] == 50_000
    assert result.stats["embedding_ann_embedded_entities"] == 49_000
    assert result.stats["embedding_ann_cache_hit"] is False
    assert result.stats["embedding_ann_cache_hits"] == 2
    assert result.stats["embedding_saturated_entities"] == expected_saturated
    assert result.stats["saturated_entities"] == expected_saturated
    assert result.stats["candidate_pairs_truncated"] is False


def test_sql_shards_are_scored_without_accumulating_the_full_frontier(monkeypatch) -> None:
    scope = SimpleNamespace(
        all_world=True,
        comparable=(),
        excluded_non_world=(),
        is_empty=False,
    )
    monkeypatch.setattr(orchestration, "candidate_type_scope", lambda *_args, **_kwargs: scope)
    monkeypatch.setattr(
        blocking_lanes, "estimate_blocked_pair_upper_bound", lambda *_args, **_kwargs: 6
    )

    def _sql_shard(*_args, **kwargs) -> BlockedCandidatePairsResult:
        index = kwargs["shard_index"]
        pairs = [_pair(f"{index}-{offset}", "x") for offset in range(3)]
        return BlockedCandidatePairsResult(
            pair_keys=pairs,
            entity_ids=set(),
            stats={"candidate_pairs_truncated": index == 2},
        )

    monkeypatch.setattr(blocking_lanes, "_blocked_candidate_pairs_from_db", _sql_shard)
    monkeypatch.setattr(
        blocking_lanes,
        "_embedding_candidate_result",
        lambda *_args, **_kwargs: None,
    )
    scored: list[tuple[list[str], bool]] = []

    result = probabilistic_candidates_from_db(
        object(),
        run=SimpleNamespace(tenant_id=None, project_id=uuid4()),
        contract=_contract({"max_candidate_pairs": 2}),
        pair_actions={},
        score_and_classify_pairs=lambda *_args, **kwargs: scored.append(
            (kwargs["batch_pair_keys"], kwargs["batch_truncated"])
        ),
        source_policy=_source_policy(),
    )

    assert len(scored) == 6
    assert all(len(batch) <= 2 for batch, _truncated in scored)
    assert [truncated for _batch, truncated in scored] == [False, False, False, False, True, True]
    assert result.stats["candidate_pairs"] == 9
    assert result.stats["candidate_pairs_truncated"] is True


def test_ann_continuation_skips_completed_sql_frontier(monkeypatch) -> None:
    scope = SimpleNamespace(
        all_world=True,
        comparable=(),
        excluded_non_world=(),
        is_empty=False,
    )
    monkeypatch.setattr(orchestration, "candidate_type_scope", lambda *_args, **_kwargs: scope)
    monkeypatch.setattr(
        orchestration, "_active_entity_count_for_scope", lambda *_args, **_kwargs: 1
    )

    def _unexpected_sql(*_args, **_kwargs):
        raise AssertionError("ANN continuation must not rebuild the completed SQL frontier")

    monkeypatch.setattr(blocking_lanes, "estimate_blocked_pair_upper_bound", _unexpected_sql)
    monkeypatch.setattr(blocking_lanes, "_blocked_candidate_pairs_from_db", _unexpected_sql)
    pair = f"{uuid4()}:{uuid4()}"
    monkeypatch.setattr(
        blocking_lanes,
        "_embedding_candidate_result",
        lambda *_args, **_kwargs: BlockedCandidatePairsResult(
            pair_keys=[pair],
            entity_ids=set(),
            stats={
                "source": "embedding_ann_candidate_pairs",
                "candidate_pairs": 1,
                "candidate_pairs_returned": 1,
                "candidate_pairs_truncated": False,
                "saturated_entities": 0,
            },
        ),
    )
    scored: list[list[str]] = []

    result = probabilistic_candidates_from_db(
        object(),
        run=SimpleNamespace(tenant_id=None, project_id=uuid4()),
        contract=_contract({"blocking_rules": ["embedding_ann"]}),
        pair_actions={},
        score_and_classify_pairs=lambda *_args, **kwargs: scored.append(kwargs["batch_pair_keys"]),
        source_policy=_source_policy(),
        embedding_frontier_entity_ids={uuid4()},
        include_sql_blocking=False,
    )

    assert scored == [[pair]]
    assert result.stats["blocking_shards"] == 0
    assert result.stats["candidate_pair_upper_bound_estimate"] == 0
    assert result.stats["sql_blocking_skipped"] is True
    assert result.stats["candidate_pairs"] == 1
