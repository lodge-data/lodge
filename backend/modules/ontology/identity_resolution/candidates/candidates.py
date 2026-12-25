"""Compatibility facade for identity-resolution candidate generation.

Tests and older callers patch scorer functions on this module. The facade keeps
that public seam while injecting the current module globals into focused
adjudication, classification, and orchestration modules at call time.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from sqlmodel import Session

from backend.models.knowledge.identity_resolution import (
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution.candidates.adjudication import (
    AdjudicationDependencies,
    adjudicate_pairs,
)
from backend.modules.ontology.identity_resolution.candidates.candidate_builders import (
    _new_candidate,
    _pair_already_claimed,
)
from backend.modules.ontology.identity_resolution.candidates.claim_conflicts import (
    _claims_by_entity,
    _hard_identifier_conflicts,
)
from backend.modules.ontology.identity_resolution.candidates.classification import (
    CandidateBatchState,
    FlushTerminalCandidates,
    score_and_classify_pairs,
)
from backend.modules.ontology.identity_resolution.candidates.embedding_lane import (
    _EMBEDDING_SAFETY_CAP_CEILING,
    DEFAULT_EMBEDDING_FRONTIER_K,
    DEFAULT_EMBEDDING_TOP_K,
    _embedding_candidate_result,
)
from backend.modules.ontology.identity_resolution.candidates.probabilistic_orchestration import (
    probabilistic_candidates_from_db,
)
from backend.modules.ontology.identity_resolution.candidates.review_band import (
    REVIEW_BAND_ANOMALY_FRACTION,
    REVIEW_BAND_GATE_FAIL_FRACTION,
    review_band_is_anomalous,
)
from backend.modules.ontology.identity_resolution.candidates.scoring_backends import (
    learned_scorer_model_path,
    learned_scorer_remote_url,
    learned_scorer_render_version,
    remote_scorer_outcome_thresholds,
    run_learned_pair_scores,
    run_llm_judge_pair_scores,
    validate_remote_scorer_contract,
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
    _sql_blocked_candidate_pairs,
)
from backend.modules.ontology.identity_resolution.decisions.terminal_decisions import (
    terminal_decision_pair_keys,
)
from backend.modules.ontology.identity_resolution.outcomes import PairResolution
from backend.modules.ontology.identity_resolution.runs.progress import ResolutionRunProgress
from backend.modules.ontology.identity_resolution.type_scope import TypeCandidateScope
from backend.modules.ontology.identity_resolution.types import CandidateBuildResult

if TYPE_CHECKING:
    from backend.modules.ontology.identity_resolution.durable_checkpoints import (
        ResolutionCheckpointStore,
    )

# Historical private name retained for direct imports in downstream tests/tools.
_CandidateBatchState = CandidateBatchState

__all__ = [
    "DEFAULT_EMBEDDING_FRONTIER_K",
    "DEFAULT_EMBEDDING_TOP_K",
    "MAX_AUTO_BLOCKING_SHARDS",
    "MAX_SPLINK_BLOCK_SIZE",
    "MAX_SPLINK_CANDIDATE_PAIRS",
    "REVIEW_BAND_ANOMALY_FRACTION",
    "REVIEW_BAND_GATE_FAIL_FRACTION",
    "_EMBEDDING_SAFETY_CAP_CEILING",
    "_blocking_limit",
    "_claims_by_entity",
    "_embedding_candidate_result",
    "_hard_identifier_conflicts",
    "_new_candidate",
    "_pair_already_claimed",
    "_sql_blocked_candidate_pairs",
    "review_band_is_anomalous",
]


def _adjudicate_pairs(
    session: Session,
    *,
    contract: EntityResolutionContract,
    entities: list[Any],
    scoreable_keys: set[str],
    progress: ResolutionRunProgress | None = None,
    checkpoint_store: ResolutionCheckpointStore | None = None,
) -> tuple[dict[str, PairResolution], dict[str, str], str | None]:
    """Delegate with scorer functions resolved from this patchable module."""

    return adjudicate_pairs(
        session,
        contract=contract,
        entities=entities,
        scoreable_keys=scoreable_keys,
        progress=progress,
        checkpoint_store=checkpoint_store,
        dependencies=AdjudicationDependencies(
            learned_scorer_remote_url=learned_scorer_remote_url,
            learned_scorer_model_path=learned_scorer_model_path,
            learned_scorer_render_version=learned_scorer_render_version,
            validate_remote_scorer_contract=validate_remote_scorer_contract,
            remote_scorer_outcome_thresholds=remote_scorer_outcome_thresholds,
            run_learned_pair_scores=run_learned_pair_scores,
            run_llm_judge_pair_scores=run_llm_judge_pair_scores,
        ),
    )


def _score_and_classify_pairs(
    session: Session,
    *,
    run: EntityResolutionRun,
    contract: EntityResolutionContract,
    batch_pair_keys: list[str],
    pair_actions: dict[str, str],
    batch_truncated: bool,
    state: CandidateBatchState,
    scope: TypeCandidateScope,
    progress: ResolutionRunProgress | None = None,
    checkpoint_store: ResolutionCheckpointStore | None = None,
) -> None:
    """Delegate classification with the facade's adjudication seam injected."""

    score_and_classify_pairs(
        session,
        run=run,
        contract=contract,
        batch_pair_keys=batch_pair_keys,
        pair_actions=pair_actions,
        batch_truncated=batch_truncated,
        state=state,
        scope=scope,
        adjudicate_pairs=_adjudicate_pairs,
        progress=progress,
        checkpoint_store=checkpoint_store,
    )


def _probabilistic_candidates_from_db(
    session: Session,
    *,
    run: EntityResolutionRun,
    contract: EntityResolutionContract,
    blocking_settings: dict[str, Any] | None = None,
    pair_actions: dict[str, str],
    source_policy: CandidateSourceContractPolicy | None = None,
    embedding_safety_cap_multiplier: int = 1,
    embedding_frontier_entity_ids: set[uuid.UUID] | None = None,
    include_sql_blocking: bool = True,
    progress: ResolutionRunProgress | None = None,
    checkpoint_store: ResolutionCheckpointStore | None = None,
    carried_review_count: int = 0,
    flush_terminal_candidates: FlushTerminalCandidates | None = None,
) -> CandidateBuildResult:
    """Delegate orchestration with classification and policy loading injected."""

    return probabilistic_candidates_from_db(
        session,
        run=run,
        contract=contract,
        blocking_settings=blocking_settings,
        pair_actions=pair_actions,
        score_and_classify_pairs=_score_and_classify_pairs,
        source_policy=source_policy,
        source_policy_loader=candidate_source_contract_policy,
        embedding_safety_cap_multiplier=embedding_safety_cap_multiplier,
        embedding_frontier_entity_ids=embedding_frontier_entity_ids,
        include_sql_blocking=include_sql_blocking,
        progress=progress,
        checkpoint_store=checkpoint_store,
        carried_review_count=carried_review_count,
        flush_terminal_candidates=flush_terminal_candidates,
        terminal_pair_key_loader=terminal_decision_pair_keys,
    )
