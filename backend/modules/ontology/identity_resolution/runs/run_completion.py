"""Completion bookkeeping for contract-backed identity-resolution runs."""

from __future__ import annotations

from collections import Counter
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_AUTO_MERGE,
    RESOLUTION_CANDIDATE_CANNOT_LINK,
    RESOLUTION_CANDIDATE_REVIEW,
    RESOLUTION_CANDIDATE_SPECIALIZATION,
    RESOLUTION_RUN_COMPLETED,
    EntityGraphRevision,
    EntityResolutionCandidate,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution.boundary_packages import (
    review_boundary_packages_from_candidates,
)
from backend.modules.ontology.identity_resolution.candidates.adjudication_constants import (
    RESOLUTION_ENGINE_DETERMINISTIC_SQL,
    resolved_by_hard_constraints,
)
from backend.modules.ontology.identity_resolution.candidates.scoring_backends import (
    SCALABLE_PROBABILISTIC_SCORING_BACKENDS,
)
from backend.modules.ontology.identity_resolution.runs.run_events import (
    publish_resolution_run_terminal_event,
)


def complete_resolution_run(
    session: Session,
    *,
    run: EntityResolutionRun,
    candidates: list[EntityResolutionCandidate],
    run_stats: dict[str, Any],
    action_counts: Counter[str],
    activation_gate: Any,
    activation_audit_metrics: dict[str, Any],
    entity_count: int,
    inserted_claims: int,
    decisions_created: int,
    streamed_candidate_count: int,
    graph_changing_decisions: int,
    revision: Any,
    candidate_compaction: dict[str, Any] | None = None,
    accepted_merge_reconciliations: int = 0,
    revision_application_decisions: int = 0,
) -> None:
    compaction = dict(candidate_compaction or {})
    compacted_count = int(compaction.get("deleted_count") or 0)
    stored_candidates = stored_candidate_count(run_stats, fallback=len(candidates))
    retained_candidates = max(0, stored_candidates - compacted_count)
    review_boundary_packages = review_boundary_package_summary(
        session,
        candidates=candidates,
        revision=revision,
    )
    generated_candidates = len(candidates) + streamed_candidate_count
    candidate_summary = {
        **_stage_storage_aliases(run_stats),
        "candidate_storage": {
            "generated": generated_candidates,
            "stored_before_compaction": stored_candidates,
            "retained": retained_candidates,
            "retained_after_compaction": retained_candidates,
            "compacted": compacted_count,
            "compaction": compaction,
        },
        "review_boundary_packages": review_boundary_packages,
    }
    run.engine = effective_resolution_engine(run.engine, run_stats)
    run.status = RESOLUTION_RUN_COMPLETED
    run.completed_at = utcnow()
    run.counts = {
        "entities_scanned": entity_count,
        "identifier_claims_inserted": inserted_claims,
        "candidates_generated": generated_candidates,
        "candidates_stored": retained_candidates,
        "candidates_compacted": compacted_count,
        "candidate_pairs_considered": candidate_pairs_considered(run_stats),
        "decisions_written": decisions_created,
        "auto_merge": action_counts.get(RESOLUTION_CANDIDATE_AUTO_MERGE, 0),
        "review": action_counts.get(RESOLUTION_CANDIDATE_REVIEW, 0),
        "cannot_link": action_counts.get(RESOLUTION_CANDIDATE_CANNOT_LINK, 0),
        "specialization": action_counts.get(RESOLUTION_CANDIDATE_SPECIALIZATION, 0),
        "review_total": int((run_stats.get("probabilistic") or {}).get("review_total", 0)),
        "review_samples_stored": action_counts.get(RESOLUTION_CANDIDATE_REVIEW, 0),
        **candidate_frontier_coverage_counts(run_stats),
        **candidate_pair_skip_counts(run_stats),
        **embedding_ann_coverage_counts(run_stats),
        "graph_changing_decisions": graph_changing_decisions,
        "accepted_merge_reconciliations": accepted_merge_reconciliations,
        "revision_application_decisions": revision_application_decisions,
        "activation_gate_status": activation_gate.status,
        "activation_gate_blocked": activation_gate.blocked,
    }
    run.metadata_json = {
        **dict(run.metadata_json or {}),
        "candidate_summary": candidate_summary,
        "activation_gate": activation_gate.to_metadata(),
        "activation_audit_metrics": activation_audit_metrics,
        "scoring_backend": run.engine,
        "graph_revision_id": str(revision.id) if revision is not None else None,
        "graph_revision_status": revision.status if revision is not None else None,
        "candidate_compaction": compaction,
        "review_boundary_packages": review_boundary_packages,
    }
    session.add(run)
    session.flush()
    # Same transaction as the completed status: a rolled-back completion must
    # not leave an event announcing a completion that never happened.
    publish_resolution_run_terminal_event(session, run=run)


def candidate_frontier_coverage_counts(run_stats: dict[str, Any]) -> dict[str, int | bool]:
    """Lift blocking completeness signals into durable run counts."""

    summaries = [
        summary
        for key in ("hard_identifier", "composite_key", "probabilistic")
        if isinstance((summary := run_stats.get(key)), dict)
    ]
    probabilistic = run_stats.get("probabilistic") or {}
    return {
        "candidate_pairs_truncated": any(
            bool(summary.get("candidate_pairs_truncated")) for summary in summaries
        ),
        "sql_blocking_truncated": bool(int(probabilistic.get("blocking_shards_truncated") or 0)),
        "saturated_entities": int(probabilistic.get("saturated_entities") or 0),
        "embedding_safety_cap": int(probabilistic.get("embedding_safety_cap") or 0),
        "embedding_reservoir_ceiling": int(probabilistic.get("embedding_reservoir_ceiling") or 0),
    }


def candidate_pair_skip_counts(run_stats: dict[str, Any]) -> dict[str, int]:
    """Lift explicit candidate exclusions into durable run counts."""

    probabilistic = run_stats.get("probabilistic") or {}
    return {
        "candidate_pairs_skipped_missing_entities": int(
            probabilistic.get("candidate_pairs_skipped_missing_entities") or 0
        ),
        "candidate_pairs_skipped_source_contract": int(
            probabilistic.get("candidate_pairs_skipped_source_contract") or 0
        ),
    }


def review_boundary_package_summary(
    session: Session,
    *,
    candidates: list[EntityResolutionCandidate],
    revision: EntityGraphRevision | None,
    sample_package_limit: int = 25,
    sample_pairs_per_boundary: int = 3,
) -> dict[str, Any]:
    """Summarize review-band work at canonical-boundary granularity."""

    review_candidates = [
        candidate for candidate in candidates if candidate.action == RESOLUTION_CANDIDATE_REVIEW
    ]
    if not review_candidates:
        return {
            "stats": {
                "considered": 0,
                "packaged_pairs": 0,
                "package_count": 0,
                "skipped_missing_entity_id": 0,
                "skipped_non_review": 0,
                "skipped_same_component": 0,
            },
            "sample_packages": [],
        }
    result = review_boundary_packages_from_candidates(
        review_candidates,
        canonical_entity_ids_by_member=_canonical_ids_for_revision(
            session,
            revision=revision,
            candidates=review_candidates,
        ),
        max_pairs_per_boundary=sample_pairs_per_boundary,
    )
    return {
        "stats": result.stats,
        "sample_packages": result.packages[: max(0, sample_package_limit)],
    }


def _canonical_ids_for_revision(
    session: Session,
    *,
    revision: EntityGraphRevision | None,
    candidates: list[EntityResolutionCandidate],
) -> dict[Any, Any]:
    if revision is None:
        return {}
    member_ids = {
        entity_id
        for candidate in candidates
        for entity_id in (candidate.source_entity_id, candidate.candidate_entity_id)
        if entity_id is not None
    }
    if not member_ids:
        return {}
    rows = (
        session.execute(
            text(
                """
                SELECT member_entity_id, canonical_entity_id
                FROM entity_graph_revision_memberships
                WHERE revision_id = :revision_id
                  AND project_id = :project_id
                  AND ((:tenant_id IS NULL AND tenant_id IS NULL) OR tenant_id = :tenant_id)
                  AND member_entity_id = ANY(:member_ids)
                  AND canonical_entity_id IS NOT NULL
                  AND membership_status IN ('active', 'merged')
                """
            ),
            {
                "revision_id": revision.id,
                "project_id": revision.project_id,
                "tenant_id": revision.tenant_id,
                "member_ids": list(member_ids),
            },
        )
        .mappings()
        .all()
    )
    return {row["member_entity_id"]: row["canonical_entity_id"] for row in rows}


def embedding_ann_coverage_counts(run_stats: dict[str, Any]) -> dict[str, int]:
    """Lift ANN embedding coverage into the operator-facing run counts.

    An entity without an embedding for the active model version is invisible
    to the ANN candidate lane, so it can never be proposed for a merge there.
    The lane reports this gap in its stats and logs it at query time,
    but that breadcrumb lives only in server logs. Surfacing the *blind*
    count in ``run.counts`` makes "this run resolved against partial ANN
    coverage" a persisted, operator-visible fact -- a silent recall hole made
    loud, in the same spirit as the review-cap drop count.

    All three are 0 when ANN blocking was not used (no embedding lane ran),
    which reads correctly as "nothing was blind".
    """

    probabilistic = run_stats.get("probabilistic") or {}
    total = int(probabilistic.get("embedding_ann_total_entities", 0))
    embedded = int(probabilistic.get("embedding_ann_embedded_entities", 0))
    return {
        "embedding_ann_total_entities": total,
        "embedding_ann_embedded_entities": embedded,
        "embedding_ann_blind_entities": max(0, total - embedded),
    }


def candidate_pairs_considered(run_stats: dict[str, Any]) -> int:
    return (
        int((run_stats.get("hard_identifier") or {}).get("candidate_pairs", 0))
        + int((run_stats.get("composite_key") or {}).get("candidate_pairs", 0))
        + int((run_stats.get("probabilistic") or {}).get("candidate_pairs", 0))
    )


def stored_candidate_count(run_stats: dict[str, Any], *, fallback: int) -> int:
    stored_counts: list[int] = []
    for key in ("hard_identifier", "composite_key", "probabilistic"):
        summary = run_stats.get(key)
        if isinstance(summary, dict) and "stored_candidates" in summary:
            stored_counts.append(int(summary.get("stored_candidates") or 0))
    if not stored_counts:
        return fallback
    return sum(stored_counts)


def _stage_storage_aliases(run_stats: dict[str, Any]) -> dict[str, Any]:
    payload = dict(run_stats)
    for key in ("hard_identifier", "composite_key", "probabilistic"):
        summary = payload.get(key)
        if not isinstance(summary, dict) or "stored_candidates" not in summary:
            continue
        payload[key] = {
            **summary,
            "stored_candidates_before_compaction": int(summary.get("stored_candidates") or 0),
        }
    return payload


def effective_resolution_engine(current_engine: str, run_stats: dict[str, Any]) -> str:
    probabilistic_stats = dict(run_stats.get("probabilistic") or {})
    if resolved_by_hard_constraints(probabilistic_stats):
        return RESOLUTION_ENGINE_DETERMINISTIC_SQL
    scoring_backend = probabilistic_stats.get("scoring_backend")
    if scoring_backend in SCALABLE_PROBABILISTIC_SCORING_BACKENDS:
        return str(scoring_backend)
    return current_engine


__all__ = [
    "candidate_frontier_coverage_counts",
    "candidate_pairs_considered",
    "complete_resolution_run",
    "effective_resolution_engine",
    "stored_candidate_count",
]
