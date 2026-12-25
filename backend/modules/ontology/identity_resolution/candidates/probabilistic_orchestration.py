"""Blocking-lane orchestration for probabilistic resolution candidates."""

from __future__ import annotations

import logging
import uuid
from collections import Counter
from typing import TYPE_CHECKING, Any, Callable

from sqlmodel import Session

from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_AUTO_MERGE,
    RESOLUTION_CANDIDATE_CANNOT_LINK,
    RESOLUTION_CANDIDATE_REVIEW,
    RESOLUTION_CANDIDATE_SPECIALIZATION,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution.candidates.blocking_lanes import (
    BlockingLanes,
)
from backend.modules.ontology.identity_resolution.candidates.classification import (
    CandidateBatchState,
    FlushTerminalCandidates,
)
from backend.modules.ontology.identity_resolution.candidates.embedding_lane import (
    _aggregate_embedding_stats,
    _effective_embedding_safety_cap,
)
from backend.modules.ontology.identity_resolution.candidates.name_abbreviation_lane import (
    NAME_ABBREVIATION_RULE,
)
from backend.modules.ontology.identity_resolution.candidates.name_trigram_blocking import (
    name_trigram_batch_size,
)
from backend.modules.ontology.identity_resolution.candidates.name_trigram_lane import (
    require_trigram_index,
    run_name_trigram_lane,
)
from backend.modules.ontology.identity_resolution.candidates.partition_checkpoints import (
    process_candidate_partition,
)
from backend.modules.ontology.identity_resolution.candidates.review_band import (
    warn_on_review_band,
)
from backend.modules.ontology.identity_resolution.candidates.scoring_backends import (
    RESOLUTION_ENGINE_LLM_JUDGE,
)
from backend.modules.ontology.identity_resolution.candidates.source_contract_policy import (
    CandidateSourceContractPolicy,
    candidate_source_contract_policy,
)
from backend.modules.ontology.identity_resolution.candidates.sql_blocking_lane import (
    MAX_AUTO_BLOCKING_SHARDS,
    MAX_SPLINK_BLOCK_SIZE,
    MAX_SPLINK_CANDIDATE_PAIRS,
    _blocking_limit,
)
from backend.modules.ontology.identity_resolution.candidates.stale_fs_rejection_lane import (
    STALE_FS_REJECTION_LANE,
    live_stale_fs_rejection_count,
    stale_fs_rejection_shard_count,
    stale_fs_rejection_shard_pairs,
)
from backend.modules.ontology.identity_resolution.common import _active_entity_count_for_scope
from backend.modules.ontology.identity_resolution.contracts_blocking import (
    SQL_ONLY_BLOCKING_ERROR,
    blocking_config_requires_semantic_lane,
)
from backend.modules.ontology.identity_resolution.decisions.stale_fs_rejections import (
    run_can_rejudge_fs_rejections,
)
from backend.modules.ontology.identity_resolution.runs.progress import ResolutionRunProgress
from backend.modules.ontology.identity_resolution.type_scope import candidate_type_scope
from backend.modules.ontology.identity_resolution.types import (
    CandidateBuildResult,
    InvalidResolutionContractError,
)

if TYPE_CHECKING:
    from backend.modules.ontology.identity_resolution.durable_checkpoints import (
        ResolutionCheckpointStore,
    )

logger = logging.getLogger(__name__)
MAX_EMBEDDING_NEIGHBOR_ROWS = 100_000


ScoreAndClassifyPairs = Callable[..., None]
SourcePolicyLoader = Callable[..., CandidateSourceContractPolicy]
TerminalPairKeyLoader = Callable[..., set[str]]


def probabilistic_candidates_from_db(
    session: Session,
    *,
    run: EntityResolutionRun,
    contract: EntityResolutionContract,
    blocking_settings: dict[str, Any] | None = None,
    pair_actions: dict[str, str],
    score_and_classify_pairs: ScoreAndClassifyPairs,
    source_policy: CandidateSourceContractPolicy | None = None,
    source_policy_loader: SourcePolicyLoader = candidate_source_contract_policy,
    embedding_safety_cap_multiplier: int = 1,
    embedding_frontier_entity_ids: set[uuid.UUID] | None = None,
    include_sql_blocking: bool = True,
    progress: ResolutionRunProgress | None = None,
    checkpoint_store: ResolutionCheckpointStore | None = None,
    carried_review_count: int = 0,
    flush_terminal_candidates: FlushTerminalCandidates | None = None,
    terminal_pair_key_loader: TerminalPairKeyLoader | None = None,
) -> CandidateBuildResult:
    """Generate complete SQL and ANN frontiers, then classify bounded batches."""

    settings = (
        blocking_settings
        if blocking_settings is not None
        else contract.splink_blocking_config or {}
    )
    if blocking_config_requires_semantic_lane(settings):
        # Hard backstop for legacy/default contracts that predate the
        # contract-layer guard: exact-name blocking alone silently
        # under-merges and the run output looks healthy, so refuse before
        # any work instead of degrading.
        raise InvalidResolutionContractError(SQL_ONLY_BLOCKING_ERROR)
    max_block_size, scoring_batch_size = sql_blocking_bounds(settings)
    if source_policy is None:
        source_policy = source_policy_loader(
            session,
            tenant_id=run.tenant_id,
            project_id=run.project_id,
            contract=contract,
        )
    scope = candidate_type_scope(
        session,
        tenant_id=run.tenant_id,
        project_id=run.project_id,
        entity_type=contract.entity_type_name,
    )
    lanes = BlockingLanes(
        session=session,
        run=run,
        contract=contract,
        settings=settings,
        policy=source_policy,
        entity_type_name=contract.entity_type_name,
        scope=scope,
        max_block_size=max_block_size,
    )
    pair_upper_bound = 0
    shards = 0
    if include_sql_blocking:
        pair_upper_bound = lanes.sql_pair_upper_bound()
        shards = blocking_shard_count(
            settings,
            pair_upper_bound=pair_upper_bound,
            scoring_batch_size=scoring_batch_size,
        )
    state = CandidateBatchState(
        scoring_backend="",
        hard_namespaces=source_policy.hard_namespaces,
        weak_namespaces=source_policy.weak_namespaces,
        concrete_identifier_roles=source_policy.concrete_roles,
        concrete_source_asset_conflicts=source_policy.concrete_source_asset_conflicts,
        concrete_strategies=source_policy.concrete_strategies,
        concrete_property_rules=source_policy.concrete_property_rules,
        flush_terminal_candidates=flush_terminal_candidates,
    )

    def score_batch(batch_pair_keys: list[str], batch_truncated: bool) -> None:
        score_and_classify_pairs(
            session,
            run=run,
            contract=contract,
            batch_pair_keys=batch_pair_keys,
            pair_actions=pair_actions,
            batch_truncated=batch_truncated,
            state=state,
            scope=scope,
            progress=progress,
            checkpoint_store=checkpoint_store,
        )

    def load_terminal_pair_keys(pair_keys: set[str]) -> set[str]:
        assert terminal_pair_key_loader is not None
        return terminal_pair_key_loader(
            session,
            tenant_id=run.tenant_id,
            project_id=run.project_id,
            entity_type_name=contract.entity_type_name,
            contract_id=contract.id,
            run=run,
            pair_keys=pair_keys,
        )

    seen_digests: set[bytes] = set()
    aggregate: Counter = Counter()
    truncated_shards = 0
    total_pairs = 0
    for shard_index in range(shards):
        processed = process_candidate_partition(
            session,
            checkpoint_store=checkpoint_store,
            run=run,
            contract=contract,
            state=state,
            pair_actions=pair_actions,
            seen_digests=seen_digests,
            progress=progress,
            lane="sql_blocking",
            shard_index=shard_index,
            shard_count=shards,
            settings=settings,
            source_policy=source_policy,
            scope=scope,
            embedding_safety_cap_multiplier=1,
            embedding_frontier_entity_ids=None,
            scoring_batch_size=scoring_batch_size,
            build_pair_result=lambda: lanes.sql_shard(shard_index, shards),
            score_batch=score_batch,
            load_excluded_pair_keys=(
                load_terminal_pair_keys if terminal_pair_key_loader is not None else None
            ),
        )
        assert processed is not None
        if processed.lane_stats.get("candidate_pairs_truncated"):
            truncated_shards += 1
        for stat_key in (
            "eligible_blocks",
            "name_blocks",
            "weak_identifier_blocks",
            "property_blocks",
            "oversized_blocks",
        ):
            aggregate[stat_key] += int(processed.lane_stats.get(stat_key) or 0)
        total_pairs += processed.fresh_pair_count

    trigram_shards = trigram_pairs = 0
    if lanes.trigram_threshold is not None and include_sql_blocking:
        trigram_shards, trigram_pairs = run_name_trigram_lane(
            source_count=_active_entity_count_for_scope(
                session, tenant_id=run.tenant_id, project_id=run.project_id, scope=scope
            ),
            batch_size=name_trigram_batch_size(settings),
            require_index=lambda count: require_trigram_index(session, count),
            progress=progress,
            process_shard=lambda index, count: process_candidate_partition(
                session,
                checkpoint_store=checkpoint_store,
                run=run,
                contract=contract,
                state=state,
                pair_actions=pair_actions,
                seen_digests=seen_digests,
                progress=progress,
                lane="name_trigram",
                shard_index=index,
                shard_count=count,
                settings=settings,
                source_policy=source_policy,
                scope=scope,
                embedding_safety_cap_multiplier=1,
                embedding_frontier_entity_ids=None,
                scoring_batch_size=scoring_batch_size,
                build_pair_result=lambda: lanes.trigram_shard(index, count),
                score_batch=score_batch,
                load_excluded_pair_keys=(
                    load_terminal_pair_keys if terminal_pair_key_loader is not None else None
                ),
            ),
        )
        total_pairs += trigram_pairs

    abbreviation_pairs = 0
    if lanes.abbreviation_enabled and include_sql_blocking:
        processed_abbreviations = process_candidate_partition(
            session,
            checkpoint_store=checkpoint_store,
            run=run,
            contract=contract,
            state=state,
            pair_actions=pair_actions,
            seen_digests=seen_digests,
            progress=progress,
            lane=NAME_ABBREVIATION_RULE,
            shard_index=0,
            shard_count=1,
            settings=settings,
            source_policy=source_policy,
            scope=scope,
            embedding_safety_cap_multiplier=1,
            embedding_frontier_entity_ids=None,
            scoring_batch_size=scoring_batch_size,
            build_pair_result=lanes.abbreviation,
            score_batch=score_batch,
            load_excluded_pair_keys=(
                load_terminal_pair_keys if terminal_pair_key_loader is not None else None
            ),
        )
        abbreviation_pairs = int(getattr(processed_abbreviations, "fresh_pair_count", 0) or 0)
        total_pairs += abbreviation_pairs

    embedding_stats: dict[str, Any] = {}
    embedding_stat_totals: Counter[str] = Counter()
    embedding_stat_maxima: Counter[str] = Counter()
    embedding_pairs_added = 0
    embedding_truncated_shards = 0
    embedding_shards_processed = 0
    embedding_cache_hits: list[bool] = []
    embedding_enabled = lanes.embedding_enabled
    embedding_source_count = 0
    embedding_shards = 1
    if embedding_enabled:
        # A canonical frontier ID can expand to several original embeddings.
        # Count the full source scope so resumed passes retain a safe upper bound.
        embedding_source_count = _active_entity_count_for_scope(
            session,
            tenant_id=run.tenant_id,
            project_id=run.project_id,
            scope=scope,
        )
        embedding_shards = embedding_shard_count(
            settings,
            source_count=embedding_source_count,
            safety_cap_multiplier=embedding_safety_cap_multiplier,
        )
    verified_embedding_inputs: set[str] = set()
    for embedding_shard_index in range(embedding_shards):
        processed = process_candidate_partition(
            session,
            checkpoint_store=checkpoint_store,
            run=run,
            contract=contract,
            state=state,
            pair_actions=pair_actions,
            seen_digests=seen_digests,
            progress=progress,
            lane="embedding_ann",
            shard_index=embedding_shard_index,
            shard_count=embedding_shards,
            settings=settings,
            source_policy=source_policy,
            scope=scope,
            embedding_safety_cap_multiplier=embedding_safety_cap_multiplier,
            embedding_frontier_entity_ids=embedding_frontier_entity_ids,
            scoring_batch_size=scoring_batch_size,
            build_pair_result=lambda: lanes.embedding_shard(
                embedding_shard_index,
                embedding_shards,
                safety_cap_multiplier=embedding_safety_cap_multiplier,
                source_frontier_entity_ids=embedding_frontier_entity_ids,
                excluded_pair_keys=pair_actions.keys(),
                verified_contexts=verified_embedding_inputs,
            ),
            score_batch=score_batch,
        )
        if processed is None:
            break
        embedding_shards_processed += 1
        if processed.lane_stats.get("candidate_pairs_truncated"):
            embedding_truncated_shards += 1
        _aggregate_embedding_stats(
            processed.lane_stats,
            values=embedding_stats,
            totals=embedding_stat_totals,
            maxima=embedding_stat_maxima,
            cache_hits=embedding_cache_hits,
        )
        embedding_pairs_added += processed.fresh_pair_count
        total_pairs += processed.fresh_pair_count
    embedding_stats.update(embedding_stat_totals)
    embedding_stats.update(embedding_stat_maxima)
    if embedding_shards_processed:
        embedding_stats.update(
            {
                "embedding_shard_count": embedding_shards,
                "embedding_shards_processed": embedding_shards_processed,
                "embedding_shards_truncated": embedding_truncated_shards,
                "embedding_source_entities_upper_bound": embedding_source_count,
            }
        )
        if embedding_cache_hits:
            embedding_stats["embedding_ann_cache_hit"] = all(embedding_cache_hits)
            embedding_stats["embedding_ann_cache_hits"] = sum(embedding_cache_hits)

    stale_fs_shards = stale_fs_pairs = 0
    if run_can_rejudge_fs_rejections(run):
        stale_fs_shards = stale_fs_rejection_shard_count(
            live_stale_fs_rejection_count(
                session,
                tenant_id=run.tenant_id,
                project_id=run.project_id,
                entity_type_name=contract.entity_type_name,
                scope=scope,
            )
        )
        # The shard count is fixed before the first shard, and shards
        # partition by pair-key hash, so a pair one shard re-decides never
        # moves another shard's membership.
        if stale_fs_shards and progress is not None:
            progress.operation_start(
                "stale_fs_rejection_rejudging",
                label="Re-checking earlier rejections",
                unit="batches",
                total=stale_fs_shards,
            )
        for stale_shard_index in range(stale_fs_shards):
            processed = process_candidate_partition(
                session,
                checkpoint_store=checkpoint_store,
                run=run,
                contract=contract,
                state=state,
                pair_actions=pair_actions,
                seen_digests=seen_digests,
                progress=progress,
                lane=STALE_FS_REJECTION_LANE,
                shard_index=stale_shard_index,
                shard_count=stale_fs_shards,
                settings=settings,
                source_policy=source_policy,
                scope=scope,
                embedding_safety_cap_multiplier=1,
                embedding_frontier_entity_ids=None,
                scoring_batch_size=scoring_batch_size,
                build_pair_result=lambda: stale_fs_rejection_shard_pairs(
                    session,
                    tenant_id=run.tenant_id,
                    project_id=run.project_id,
                    entity_type_name=contract.entity_type_name,
                    scope=scope,
                    shard_count=stale_fs_shards,
                    shard_index=stale_shard_index,
                ),
                score_batch=score_batch,
                load_excluded_pair_keys=(
                    load_terminal_pair_keys if terminal_pair_key_loader is not None else None
                ),
            )
            if processed is None:
                break
            stale_fs_pairs += processed.fresh_pair_count
            if progress is not None:
                progress.operation_progress_set(stale_shard_index + 1)
        if stale_fs_shards and progress is not None:
            progress.operation_clear()
        total_pairs += stale_fs_pairs

    review_total = state.action_totals.get(RESOLUTION_CANDIDATE_REVIEW, 0) + carried_review_count
    warn_on_review_band(contract, review_total=review_total, total_pairs=total_pairs)
    return CandidateBuildResult(
        candidates=state.candidates,
        stats={
            "source": "sql_blocked_candidate_pairs",
            "blocking_shards": shards,
            "blocking_shards_truncated": truncated_shards,
            "sql_blocking_skipped": not include_sql_blocking,
            "candidate_pair_upper_bound_estimate": pair_upper_bound,
            "scoring_batch_size": scoring_batch_size,
            "eligible_blocks": aggregate["eligible_blocks"],
            "name_blocks": aggregate["name_blocks"],
            "weak_identifier_blocks": aggregate["weak_identifier_blocks"],
            "property_blocks": aggregate["property_blocks"],
            "name_trigram_shards": trigram_shards,
            "name_trigram_pairs_added": trigram_pairs,
            "name_abbreviation_pairs_added": abbreviation_pairs,
            "stale_fs_rejection_shards": stale_fs_shards,
            "stale_fs_rejection_pairs_added": stale_fs_pairs,
            "oversized_blocks": aggregate["oversized_blocks"],
            "candidate_pairs": total_pairs,
            "candidate_pairs_returned": total_pairs,
            "candidate_pairs_truncated": (truncated_shards > 0 or embedding_truncated_shards > 0),
            "max_block_size": max_block_size,
            **embedding_stats,
            "embedding_pairs_added": embedding_pairs_added,
            "saturated_entities": int(embedding_stat_totals.get("embedding_saturated_entities", 0)),
            "stored_candidates": state.stored_candidates,
            "streamed_action_counts": dict(sorted(state.streamed_action_totals.items())),
            "streamed_decisions_written": state.streamed_decisions_written,
            "review_total": review_total,
            "review_samples_stored": state.review_samples_stored,
            "carried_review_total": carried_review_count,
            "auto_merge": state.action_totals.get(RESOLUTION_CANDIDATE_AUTO_MERGE, 0),
            "cannot_link": state.action_totals.get(RESOLUTION_CANDIDATE_CANNOT_LINK, 0),
            "specialization": state.action_totals.get(RESOLUTION_CANDIDATE_SPECIALIZATION, 0),
            "auto_merge_hard_identifier_conflicts": 0,
            "blocked_hard_identifier_conflicts": state.source_kind_totals.get("cannot_link", 0),
            "outcome_counts": dict(sorted(state.outcome_totals.items())),
            "scoring_backend": state.scoring_backend or RESOLUTION_ENGINE_LLM_JUDGE,
            "scoring_error": state.scoring_error,
            "source_kind_counts": dict(sorted(state.source_kind_totals.items())),
            "auto_merge_blocked_reasons": dict(sorted(state.auto_merge_blocked_totals.items())),
            "candidate_storage_policy": dict(contract.candidate_storage_policy or {}),
            "candidate_entities_loaded": state.entities_loaded,
            "candidate_pairs_skipped_missing_entities": state.skipped_missing_entities,
            "candidate_pairs_skipped_source_contract": state.skipped_source_contract,
            "candidate_pairs_rejected_before_scoring": state.prefiltered_conflict_pairs,
            "candidate_pairs_adjudication_requested": state.scoreable_pairs,
        },
    )


def sql_blocking_bounds(settings: dict[str, Any]) -> tuple[int, int]:
    """``(max_block_size, max_candidate_pairs)`` of a contract's blocking config."""

    max_block_size = _blocking_limit(
        settings,
        key="max_block_size",
        default=200,
        minimum=2,
        maximum=MAX_SPLINK_BLOCK_SIZE,
        coverage_affecting=True,
    )
    scoring_batch_size = _blocking_limit(
        settings,
        key="max_candidate_pairs",
        default=100_000,
        minimum=1,
        maximum=MAX_SPLINK_CANDIDATE_PAIRS,
    )
    return max_block_size, scoring_batch_size


def blocking_shard_count(
    settings: dict[str, Any],
    *,
    pair_upper_bound: int,
    scoring_batch_size: int,
) -> int:
    configured_shards = settings.get("blocking_shards")
    if configured_shards is not None:
        return min(max(int(configured_shards), 1), MAX_AUTO_BLOCKING_SHARDS)
    needed_shards = max(-(-pair_upper_bound // max(scoring_batch_size, 1)), 1)
    if needed_shards > MAX_AUTO_BLOCKING_SHARDS:
        logger.warning(
            "Auto-sharding capped at %d shards (needed %d for ~%d estimated "
            "pairs at batch size %d); any shard exceeding its memory ceiling "
            "reports truncation and the activation gate withholds merges",
            MAX_AUTO_BLOCKING_SHARDS,
            needed_shards,
            pair_upper_bound,
            scoring_batch_size,
        )
    return min(needed_shards, MAX_AUTO_BLOCKING_SHARDS)


def embedding_shard_count(
    settings: dict[str, Any], *, source_count: int, safety_cap_multiplier: int = 1
) -> int:
    # Neighbor rows are loaded and grouped before the scoring frontier is chosen.
    # Later passes widen that reservoir without increasing the scoring frontier.
    reservoir = _effective_embedding_safety_cap(settings, safety_cap_multiplier)
    pair_upper_bound = max(source_count, 0) * reservoir
    needed_shards = max(
        -(-pair_upper_bound // MAX_EMBEDDING_NEIGHBOR_ROWS),
        int(settings.get("embedding_shards") or 1),
        1,
    )
    if needed_shards > MAX_AUTO_BLOCKING_SHARDS:
        logger.warning(
            "Embedding source auto-sharding capped at %d shards (needed %d for "
            "~%d raw neighbor rows); truncated shards remain visible and "
            "prevent completeness certification",
            MAX_AUTO_BLOCKING_SHARDS,
            needed_shards,
            pair_upper_bound,
        )
    return min(needed_shards, MAX_AUTO_BLOCKING_SHARDS)
