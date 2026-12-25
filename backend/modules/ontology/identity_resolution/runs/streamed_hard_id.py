"""Eligibility and bookkeeping for external-memory hard-ID resolution."""

from __future__ import annotations

import logging
import uuid
from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_AUTO_MERGE,
    RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution.candidates.accepted_candidates import (
    unapplied_accepted_merge_run_ids_and_count,
)
from backend.modules.ontology.identity_resolution.candidates.component_validation import (
    RELATIONSHIP_COLLAPSE_BLOCK_REASON,
    ComponentValidationStats,
)
from backend.modules.ontology.identity_resolution.candidates.run_candidates import (
    candidate_pair_actions,
)
from backend.modules.ontology.identity_resolution.hard_ids.candidate_spool import (
    HardIdentifierSpoolStats,
    hard_identifier_spool_fast_path_blocker,
    mark_direct_relationship_collapses,
    populate_hard_identifier_spool,
    write_hard_identifier_spool_decisions,
)
from backend.modules.ontology.identity_resolution.name_rules.name_rule_store import (
    stored_name_rules,
)
from backend.modules.ontology.identity_resolution.types import (
    entity_unique_composite_key_specs,
    entity_unique_identifier_namespaces,
)

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from backend.modules.ontology.identity_resolution.runs.progress import (
        ResolutionRunProgress,
        SessionFactory,
    )


@dataclass(frozen=True)
class StreamedHardDecisionResult:
    decisions_created: int
    candidate_count: int
    stored_candidates: int
    graph_changing_decisions: int
    frontier_entity_ids: set[uuid.UUID]
    reconciliation_run_ids: list[uuid.UUID]
    reconciliation_count: int


def prepare_streamed_hard_identifier_preflight(
    session: Session,
    *,
    run: EntityResolutionRun,
    contract: EntityResolutionContract,
    active_revision_id: uuid.UUID | None,
    reuse_open_reviews: bool,
) -> tuple[dict[str, object], Counter[str]] | None:
    """Prepare the external-memory lane for isolated deterministic groups."""

    namespaces = entity_unique_identifier_namespaces(contract)
    if (
        contract.strategy != RESOLUTION_STRATEGY_DETERMINISTIC_ONLY
        or contract.entity_type_name == "*"
        or len(namespaces) != 1
        or entity_unique_composite_key_specs(contract)
        or stored_name_rules(contract)
        or reuse_open_reviews
    ):
        return None
    (
        reconciliation_run_ids,
        reconciliation_count,
        reconciliation_sources_complete,
    ) = unapplied_accepted_merge_run_ids_and_count(session, run=run)
    if not reconciliation_sources_complete:
        logger.info(
            "external hard-identifier candidate lane refused run %s: "
            "reconciliation_source_run_missing",
            run.id,
        )
        return None
    pair_actions, carried_review_count = candidate_pair_actions(
        session,
        run=run,
        reuse_open_reviews=False,
    )
    if carried_review_count:
        return None
    stats = populate_hard_identifier_spool(
        session,
        run=run,
        contract=contract,
        namespace=next(iter(namespaces)),
        pair_actions=pair_actions,
    )
    if stats.reconciled != reconciliation_count:
        logger.info(
            "external hard-identifier candidate lane refused run %s: "
            "reconciliation_coverage_mismatch (%d/%d)",
            run.id,
            stats.reconciled,
            reconciliation_count,
        )
        return None
    blocker = hard_identifier_spool_fast_path_blocker(
        session,
        run=run,
        contract=contract,
        active_revision_id=active_revision_id,
    )
    if blocker is not None:
        logger.info(
            "external hard-identifier candidate lane refused run %s: %s",
            run.id,
            blocker,
        )
        return None
    run_stats = streamed_hard_run_stats(stats)
    run_stats["accepted_decision_reconciliation"] = {
        "count": reconciliation_count,
        "source_run_ids": [str(run_id) for run_id in reconciliation_run_ids],
    }
    return run_stats, Counter(
        {RESOLUTION_CANDIDATE_AUTO_MERGE: stats.auto_merge + stats.reconciled}
    )


def streamed_hard_run_stats(stats: HardIdentifierSpoolStats) -> dict[str, object]:
    hard_stats = {
        "candidate_pairs": stats.candidate_pairs,
        "identifier_blocks": stats.identifier_blocks,
        "largest_identifier_block": stats.largest_identifier_block,
        "duplicate_entities_loaded": stats.duplicate_entities_loaded,
        "auto_merge": stats.auto_merge + stats.reconciled,
        "cannot_link": 0,
        "stored_candidates": 0,
        "auto_merge_hard_identifier_conflicts": 0,
        "blocked_hard_identifier_conflicts": 0,
        "candidate_pairs_truncated": False,
        "conflict_blocks_truncated": 0,
        "source": "sql_grouped_claims",
        "implementation": "postgres_external_pair_spool",
        "candidate_persistence": "preflight_only",
    }
    return {
        "strategy": RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
        "name_rule": {"skipped": "no_name_rules"},
        "hard_identifier": hard_stats,
        "composite_key": {"skipped": "no_composite_keys"},
        "probabilistic": {"skipped": "deterministic_only_strategy"},
    }


def classify_streamed_hard_identifier_spool(
    session: Session,
    *,
    run: EntityResolutionRun,
    preflight_stats: dict[str, object],
    preflight_action_counts: Counter[str],
) -> tuple[dict[str, object], Counter[str], ComponentValidationStats]:
    held_for_review = mark_direct_relationship_collapses(session, run=run)
    return (
        preflight_stats,
        preflight_action_counts,
        ComponentValidationStats(
            held_for_review=held_for_review,
            blocked_as_cannot_link=0,
            blocked_reasons=(
                {RELATIONSHIP_COLLAPSE_BLOCK_REASON: held_for_review} if held_for_review else {}
            ),
        ),
    )


def write_streamed_hard_identifier_run_decisions(
    session: Session,
    *,
    durable_session_factory: SessionFactory | None,
    run: EntityResolutionRun,
    contract: EntityResolutionContract,
    actor_id: uuid.UUID | None,
    apply_auto_merge: bool,
    stage_timings: dict[str, float],
    progress: ResolutionRunProgress | None,
    run_stats: dict[str, object],
) -> StreamedHardDecisionResult:
    if not apply_auto_merge:
        suppress_streamed_reconciliation_application(run_stats)
    decisions_created, stored_candidates, frontier_entity_ids = (
        write_hard_identifier_spool_decisions(
            session,
            durable_session_factory=durable_session_factory,
            run=run,
            contract=contract,
            actor_id=actor_id,
            apply_auto_merge=apply_auto_merge,
            stage_timings=stage_timings,
            progress=progress,
        )
    )
    hard_stats = run_stats.get("hard_identifier")
    if isinstance(hard_stats, dict):
        hard_stats["stored_candidates"] = stored_candidates
    reconciliation_count = streamed_reconciliation_count(run_stats)
    return StreamedHardDecisionResult(
        decisions_created=decisions_created,
        candidate_count=hard_identifier_candidate_pair_count(run_stats),
        stored_candidates=stored_candidates,
        graph_changing_decisions=(
            accepted_run_decision_count(session, run=run) + reconciliation_count
        ),
        frontier_entity_ids=frontier_entity_ids,
        reconciliation_run_ids=streamed_reconciliation_run_ids(run_stats),
        reconciliation_count=reconciliation_count,
    )


def accepted_run_decision_count(session: Session, *, run: EntityResolutionRun) -> int:
    count = session.execute(
        text(
            """
            SELECT count(*)::bigint
            FROM entity_resolution_decisions
            WHERE resolution_run_id = :run_id
              AND status = 'accepted'
            """
        ),
        {"run_id": run.id},
    ).scalar_one()
    return int(count or 0)


def hard_identifier_candidate_pair_count(run_stats: dict[str, object]) -> int:
    hard_stats = run_stats.get("hard_identifier")
    if not isinstance(hard_stats, dict):
        return 0
    return int(hard_stats.get("candidate_pairs") or 0)


def streamed_reconciliation_count(run_stats: dict[str, object]) -> int:
    reconciliation = run_stats.get("accepted_decision_reconciliation")
    return int(reconciliation.get("count") or 0) if isinstance(reconciliation, dict) else 0


def streamed_reconciliation_run_ids(run_stats: dict[str, object]) -> list[uuid.UUID]:
    reconciliation = run_stats.get("accepted_decision_reconciliation")
    if not isinstance(reconciliation, dict):
        return []
    return [uuid.UUID(str(value)) for value in reconciliation.get("source_run_ids") or []]


def suppress_streamed_reconciliation_application(run_stats: dict[str, object]) -> None:
    """Keep discovered prior decisions out of a gated or proposal-only application."""

    run_stats["accepted_decision_reconciliation"] = {
        "count": 0,
        "source_run_ids": [],
    }


__all__ = [
    "accepted_run_decision_count",
    "classify_streamed_hard_identifier_spool",
    "hard_identifier_candidate_pair_count",
    "prepare_streamed_hard_identifier_preflight",
    "streamed_hard_run_stats",
    "streamed_reconciliation_count",
    "streamed_reconciliation_run_ids",
    "suppress_streamed_reconciliation_application",
    "write_streamed_hard_identifier_run_decisions",
]
