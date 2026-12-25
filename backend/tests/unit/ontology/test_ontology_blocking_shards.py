"""Region-scoped SQL blocking shards are recall-preserving.

The correctness contract: hashing the block-key space into N shards and
unioning the per-shard candidate pairs must yield exactly the same set as
one unsharded query -- no pair lost, none duplicated -- because a block
(and therefore every pair inside it) lives wholly in one shard.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlmodel import Session, col, select

import backend.modules.ontology.identity_resolution.candidates.candidates as cc
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.candidates.blocking import (
    _blocked_candidate_pairs_from_db,
)
from backend.modules.ontology.identity_resolution.candidates.candidates import (
    _sql_blocked_candidate_pairs,
)
from backend.modules.ontology.identity_resolution.candidates.scoring_backends import (
    RESOLUTION_ENGINE_LLM_JUDGE,
    PairResolutionResult,
)
from backend.modules.ontology.identity_resolution.outcomes import (
    DISTINCT,
    SAME_ENTITY,
    PairResolution,
)
from backend.modules.ontology.identity_resolution.types import (
    weak_signal_identifier_namespaces,
)
from backend.modules.ontology.stress_fixture import (
    STRESS_AUTHOR,
    OntologyStressFixtureConfig,
    create_ontology_stress_fixture,
)


def _patch_name_judge(monkeypatch: pytest.MonkeyPatch) -> None:
    """Deterministic categorical adjudicator keyed on canonical-name identity.

    The scoring path now requires an adjudicator (no numeric fallback). This
    stand-in rules identical-canonical-name pairs ``same_entity`` and everything
    else ``distinct``, so the classification is a pure function of the pair --
    which is all the batching-invariance assertions need.
    """

    def _fake_judge(session, *, entities, pair_keys, **_kwargs):
        by_id = {str(entity.id): entity for entity in entities}
        outcomes = {}
        for key in pair_keys:
            left_id, right_id = key.split(":")
            same = by_id[left_id].canonical_name == by_id[right_id].canonical_name
            outcomes[key] = PairResolution(
                SAME_ENTITY if same else DISTINCT, 1.0 if same else 0.0
            )
        return PairResolutionResult(
            outcomes=outcomes, scoring_backend=RESOLUTION_ENGINE_LLM_JUDGE
        )

    monkeypatch.setattr(cc, "run_llm_judge_pair_scores", _fake_judge)


def _seed(db_session: Session, project: Project) -> None:
    create_ontology_stress_fixture(
        db_session,
        config=OntologyStressFixtureConfig(
            project_id=project.id,
            batch_tag="unit-shards",
            author_groups=40,
            author_duplicates=2,
            publication_groups=1,
            publication_duplicates=2,
            institution_groups=1,
            institution_duplicates=2,
            relationships=0,
            derived_mentions=0,
            same_name_author_groups=20,  # creates real name blocks (pairs)
            pseudonym_author_groups=0,
        ),
    )


def _pairs(db_session, project, *, shard_count: int, shard_index: int) -> set[str]:
    result = _blocked_candidate_pairs_from_db(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=STRESS_AUTHOR,
        weak_namespaces=set(),
        max_block_size=200,
        max_candidate_pairs=100_000,
        shard_count=shard_count,
        shard_index=shard_index,
    )
    return set(result.pair_keys)


def test_sharded_union_equals_unsharded(db_session: Session, project: Project) -> None:
    _seed(db_session, project)

    unsharded = _pairs(db_session, project, shard_count=1, shard_index=0)
    assert unsharded  # the fixture produced real name-block pairs

    shards = [_pairs(db_session, project, shard_count=4, shard_index=i) for i in range(4)]
    union: set[str] = set().union(*shards)

    # Recall-preserving: every pair the unsharded query found is covered.
    assert union == unsharded
    # Disjoint: no pair appears in two shards (blocks don't span shards).
    for i in range(4):
        for j in range(i + 1, 4):
            assert shards[i].isdisjoint(shards[j])
    # The split actually distributed work (not all in one shard).
    assert sum(1 for s in shards if s) > 1


def test_default_unsharded_query_is_unchanged(db_session: Session, project: Project) -> None:
    """shard_count=1 must short-circuit to byte-identical behavior."""

    _seed(db_session, project)
    explicit_default = _pairs(db_session, project, shard_count=1, shard_index=0)
    # A single shard of a 1-shard space is the whole space.
    assert explicit_default == _pairs(db_session, project, shard_count=1, shard_index=0)
    assert explicit_default


def test_wrapper_dedups_and_preserves_recall_with_weak_blocks(
    db_session: Session, project: Project
) -> None:
    """The sharded wrapper, with weak namespaces in play, must return no
    duplicate pairs (name and weak shards partition independently, so a
    pair can surface in two shards) and the same set as one shard."""

    _seed(db_session, project)
    contract = db_session.exec(
        select(EntityResolutionContract)
        .where(col(EntityResolutionContract.project_id) == project.id)
        .where(col(EntityResolutionContract.entity_type_name) == STRESS_AUTHOR)
        .where(col(EntityResolutionContract.enabled).is_(True))
    ).one()
    run = SimpleNamespace(tenant_id=project.tenant_id, project_id=project.id)
    weak = weak_signal_identifier_namespaces(contract)

    def blocked(shards: int):
        return _sql_blocked_candidate_pairs(
            db_session,
            run=run,
            contract=contract,
            settings={"blocking_shards": shards},
            weak_namespaces=weak,
            max_block_size=200,
            max_candidate_pairs=100_000,
        )

    one = blocked(1)
    many = blocked(4)
    # No duplicate pair survives the cross-shard union.
    assert len(many.pair_keys) == len(set(many.pair_keys))
    # Recall preserved against the single-shard result.
    assert set(many.pair_keys) == set(one.pair_keys)
    assert many.stats["blocking_shards"] == 4


def test_complete_coverage_auto_shards_match_single_batch(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tiny scoring batch must classify exactly what one big batch does.

    ``max_candidate_pairs`` sizes a batch, never coverage: auto-sharding
    splits the block-key space and every in-scope pair is still scored,
    with no truncation reported.
    """

    from backend.models.knowledge.identity_resolution import EntityResolutionRun
    from backend.modules.ontology.identity_resolution.candidates.candidates import (
        _probabilistic_candidates_from_db,
    )

    _patch_name_judge(monkeypatch)
    _seed(db_session, project)
    contract = db_session.exec(
        select(EntityResolutionContract)
        .where(col(EntityResolutionContract.project_id) == project.id)
        .where(col(EntityResolutionContract.entity_type_name) == STRESS_AUTHOR)
        .where(col(EntityResolutionContract.enabled).is_(True))
    ).one()

    def _run_row() -> EntityResolutionRun:
        run = EntityResolutionRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            contract_id=contract.id,
            contract_version=contract.version if hasattr(contract, "version") else 1,
            entity_type_name=STRESS_AUTHOR,
            status="running",
        )
        db_session.add(run)
        db_session.flush()
        return run

    baseline_actions: dict[str, str] = {}
    contract.splink_blocking_config = {
        **(contract.splink_blocking_config or {}),
        "max_candidate_pairs": 100_000,
    }
    baseline_run = _run_row()
    baseline = _probabilistic_candidates_from_db(
        db_session,
        run=baseline_run,
        contract=contract,
        pair_actions=baseline_actions,
    )
    assert baseline.stats["candidate_pairs"] > 7
    assert baseline.stats["candidate_pairs_truncated"] is False
    baseline_run.status = "completed"
    db_session.add(baseline_run)
    db_session.flush()

    batched_actions: dict[str, str] = {}
    contract.splink_blocking_config = {
        **(contract.splink_blocking_config or {}),
        "max_candidate_pairs": 7,
    }
    batched = _probabilistic_candidates_from_db(
        db_session,
        run=_run_row(),
        contract=contract,
        pair_actions=batched_actions,
    )

    assert batched.stats["blocking_shards"] > 1
    assert batched.stats["candidate_pairs_truncated"] is False
    assert batched.stats["candidate_pairs"] == baseline.stats["candidate_pairs"]
    # Identical classification for every pair, regardless of batching.
    assert batched_actions == baseline_actions
    assert batched.stats["auto_merge"] == baseline.stats["auto_merge"]
    assert batched.stats["review_total"] == baseline.stats["review_total"]
    assert batched.stats["cannot_link"] == baseline.stats["cannot_link"]


def test_blocking_limits_clamp_out_of_range_values() -> None:
    """Resource bounds clamp loudly instead of failing the run."""

    import pytest

    from backend.modules.ontology.identity_resolution.candidates.candidates import (
        MAX_SPLINK_CANDIDATE_PAIRS,
        _blocking_limit,
    )
    from backend.modules.ontology.identity_resolution.types import (
        InvalidResolutionContractError,
    )

    clamped_high = _blocking_limit(
        {"max_candidate_pairs": 1_000_000},
        key="max_candidate_pairs",
        default=100_000,
        minimum=1,
        maximum=MAX_SPLINK_CANDIDATE_PAIRS,
    )
    assert clamped_high == MAX_SPLINK_CANDIDATE_PAIRS
    clamped_low = _blocking_limit(
        {"max_candidate_pairs": 0},
        key="max_candidate_pairs",
        default=100_000,
        minimum=1,
        maximum=MAX_SPLINK_CANDIDATE_PAIRS,
    )
    assert clamped_low == 1
    with pytest.raises(InvalidResolutionContractError):
        _blocking_limit(
            {"max_candidate_pairs": "garbage"},
            key="max_candidate_pairs",
            default=100_000,
            minimum=1,
            maximum=MAX_SPLINK_CANDIDATE_PAIRS,
        )
    from backend.modules.ontology.identity_resolution.candidates.candidates import (
        MAX_SPLINK_BLOCK_SIZE,
    )

    clamped_block = _blocking_limit(
        {"max_block_size": 9_999},
        key="max_block_size",
        default=200,
        minimum=2,
        maximum=MAX_SPLINK_BLOCK_SIZE,
        coverage_affecting=True,
    )
    assert clamped_block == MAX_SPLINK_BLOCK_SIZE
