"""Candidate construction helpers for identity-resolution runs."""

from __future__ import annotations

import uuid
from collections import Counter
from typing import TYPE_CHECKING, Any

from sqlmodel import Session

from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_AUTO_MERGE,
    RESOLUTION_CANDIDATE_CANNOT_LINK,
    RESOLUTION_CANDIDATE_REVIEW,
    RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
    RESOLUTION_STRATEGY_DISABLED,
    EntityResolutionCandidate,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution.candidates.candidates import (
    _probabilistic_candidates_from_db,
)
from backend.modules.ontology.identity_resolution.candidates.classification import (
    FlushTerminalCandidates,
)
from backend.modules.ontology.identity_resolution.candidates.source_contract_policy import (
    candidate_source_contract_policy,
    wildcard_uses_concrete_source_contracts,
)
from backend.modules.ontology.identity_resolution.composite_keys.composite_keys import (
    _composite_key_candidates_from_db,
)
from backend.modules.ontology.identity_resolution.decisions.terminal_decisions import (
    existing_specialization_pair_actions,
    protected_cannot_link_pair_actions,
    reusable_open_review_pair_actions,
)
from backend.modules.ontology.identity_resolution.hard_ids.hard_ids import (
    _hard_identifier_candidates_from_db,
)
from backend.modules.ontology.identity_resolution.name_rules import (
    _name_rule_candidates_from_db,
)
from backend.modules.ontology.identity_resolution.runs.progress import (
    ResolutionRunProgress,
)
from backend.modules.ontology.identity_resolution.runs.run_tuning import (
    effective_run_blocking_settings,
)
from backend.modules.ontology.identity_resolution.types import CandidateBuildResult

if TYPE_CHECKING:
    from backend.modules.ontology.identity_resolution.durable_checkpoints import (
        ResolutionCheckpointStore,
    )


def build_candidate_results(
    session: Session,
    *,
    run: EntityResolutionRun,
    contract: EntityResolutionContract,
    persist_candidates: bool,
    include_probabilistic_candidates: bool,
    embedding_safety_cap_multiplier: int = 1,
    embedding_frontier_entity_ids: set[uuid.UUID] | None = None,
    include_sql_blocking: bool = True,
    progress: ResolutionRunProgress | None = None,
    checkpoint_store: ResolutionCheckpointStore | None = None,
    reuse_open_reviews: bool = False,
    flush_terminal_candidates: FlushTerminalCandidates | None = None,
) -> tuple[list[EntityResolutionCandidate], dict[str, Any], Counter[str]]:
    if progress is not None:
        progress.stage("blocking")
    candidates: list[EntityResolutionCandidate] = []
    pair_actions, carried_review_count = candidate_pair_actions(
        session,
        run=run,
        reuse_open_reviews=reuse_open_reviews,
    )
    run_stats: dict[str, Any] = {
        "strategy": contract.strategy,
        "probabilistic": {},
        "hard_identifier": {},
    }
    if contract.strategy == RESOLUTION_STRATEGY_DISABLED:
        hard_result = CandidateBuildResult(
            candidates=[],
            stats={"skipped": "strategy_disabled"},
        )
        composite_result = CandidateBuildResult(
            candidates=[],
            stats={"skipped": "strategy_disabled"},
        )
        name_rule_result = CandidateBuildResult(
            candidates=[],
            stats={"skipped": "strategy_disabled"},
        )
        probabilistic_result = CandidateBuildResult(
            candidates=[],
            stats={"skipped": "strategy_disabled"},
        )
    else:
        source_policy = candidate_source_contract_policy(
            session,
            tenant_id=run.tenant_id,
            project_id=run.project_id,
            contract=contract,
        )
        if wildcard_uses_concrete_source_contracts(
            contract,
            source_policy.concrete_roles,
        ):
            hard_result = CandidateBuildResult(
                candidates=[],
                stats={"skipped": "source_aware_wildcard_contract_policy"},
            )
        else:
            hard_result = _hard_identifier_candidates_from_db(
                session,
                run=run,
                contract=contract,
                pair_actions=pair_actions,
                persist_candidates=persist_candidates,
                progress=progress,
            )
        candidates.extend(hard_result.candidates)
        composite_result = _composite_key_candidates_from_db(
            session,
            run=run,
            contract=contract,
            pair_actions=pair_actions,
            persist_candidates=persist_candidates,
        )
        candidates.extend(composite_result.candidates)
        # Approved name rules run before any scoring and claim their pairs, so
        # the adjudicator is never asked about a group an operator has already
        # settled. Ordering is the whole mechanism: claiming after scoring would
        # save nothing.
        name_rule_result = _name_rule_candidates_from_db(
            session,
            run=run,
            contract=contract,
            pair_actions=pair_actions,
            persist_candidates=persist_candidates,
        )
        candidates.extend(name_rule_result.candidates)
        if contract.strategy == RESOLUTION_STRATEGY_DETERMINISTIC_ONLY:
            probabilistic_result = CandidateBuildResult(
                candidates=[],
                stats={"skipped": "deterministic_only_strategy"},
            )
        elif include_probabilistic_candidates:
            probabilistic_result = _probabilistic_candidates_from_db(
                session,
                run=run,
                contract=contract,
                blocking_settings=effective_run_blocking_settings(
                    session,
                    run=run,
                    contract=contract,
                ),
                pair_actions=pair_actions,
                source_policy=source_policy,
                embedding_safety_cap_multiplier=embedding_safety_cap_multiplier,
                embedding_frontier_entity_ids=embedding_frontier_entity_ids,
                include_sql_blocking=include_sql_blocking,
                progress=progress,
                checkpoint_store=checkpoint_store,
                carried_review_count=carried_review_count,
                flush_terminal_candidates=flush_terminal_candidates,
            )
            candidates.extend(probabilistic_result.candidates)
        else:
            probabilistic_result = CandidateBuildResult(
                candidates=[],
                stats={"skipped": "activation_preflight_deferred"},
            )
    run_stats["name_rule"] = name_rule_result.stats
    run_stats["hard_identifier"] = hard_result.stats
    run_stats["composite_key"] = composite_result.stats
    run_stats["probabilistic"] = probabilistic_result.stats
    action_counts = _candidate_action_counts(
        candidates,
        hard_result,
        composite_result,
        name_rule_result,
        probabilistic_result,
    )
    action_counts[RESOLUTION_CANDIDATE_REVIEW] += carried_review_count
    return candidates, run_stats, action_counts


def candidate_pair_actions(
    session: Session,
    *,
    run: EntityResolutionRun,
    reuse_open_reviews: bool,
) -> tuple[dict[str, str], int]:
    """Load pair precedence once for in-memory and external candidate lanes."""

    reusable_reviews = (
        reusable_open_review_pair_actions(session, run=run) if reuse_open_reviews else {}
    )
    pair_actions = dict(reusable_reviews)
    terminal_actions = existing_specialization_pair_actions(session, run=run)
    terminal_actions.update(
        protected_cannot_link_pair_actions(
            session,
            run=run,
            include_automated=False,
        )
    )
    pair_actions.update(terminal_actions)
    return pair_actions, len(set(reusable_reviews) - set(terminal_actions))


def _candidate_action_counts(
    candidates: list[EntityResolutionCandidate],
    *results: CandidateBuildResult,
) -> Counter[str]:
    counts = Counter(candidate.action for candidate in candidates)
    streamed_any = False
    for result in results:
        streamed = result.stats.get("streamed_action_counts") or {}
        if not isinstance(streamed, dict):
            continue
        streamed_any = streamed_any or bool(streamed)
        counts.update({str(action): int(count) for action, count in streamed.items()})
    if candidates or streamed_any:
        return counts
    for result in results:
        stats = result.stats
        counts[RESOLUTION_CANDIDATE_AUTO_MERGE] += int(stats.get("auto_merge") or 0)
        counts[RESOLUTION_CANDIDATE_CANNOT_LINK] += int(stats.get("cannot_link") or 0)
        counts[RESOLUTION_CANDIDATE_REVIEW] += int(stats.get("review_samples_stored") or 0)
    return counts
