"""Candidate retention policy for aggregate-first resolution runs."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import same_scope_sql
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_AUTO_MERGE,
    RESOLUTION_CANDIDATE_CANNOT_LINK,
    RESOLUTION_CANDIDATE_REVIEW,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.modules.ontology.active_revision_access import active_entity_graph_revision_pointer

_COMPACTABLE_ACTIONS = (
    RESOLUTION_CANDIDATE_AUTO_MERGE,
    RESOLUTION_CANDIDATE_CANNOT_LINK,
)


def compact_resolution_candidates(
    session: Session,
    *,
    run: EntityResolutionRun,
    contract: EntityResolutionContract,
) -> dict[str, Any]:
    """Delete decision-backed candidates that the contract does not retain."""

    policy = dict(contract.candidate_storage_policy or {})
    mode = str(policy.get("mode") or "aggregate_first")
    if mode != "aggregate_first":
        return _empty_compaction(policy)
    if policy.get("retain_decision_candidates") is True:
        return _empty_compaction(policy)

    retain_actions = set(policy.get("retain_actions") or [RESOLUTION_CANDIDATE_REVIEW])
    compactable_actions = [
        action for action in _COMPACTABLE_ACTIONS if action not in retain_actions
    ]
    if not compactable_actions:
        return _empty_compaction(policy)

    rows = session.execute(
        text(
            """
            WITH deleted AS (
                DELETE FROM entity_resolution_candidates
                WHERE run_id = :run_id
                  AND project_id = :project_id
                  AND ((:tenant_id IS NULL AND tenant_id IS NULL) OR tenant_id = :tenant_id)
                  AND action = ANY(:compactable_actions)
                  AND decision_id IS NOT NULL
                RETURNING action
            )
            SELECT action, count(*)::bigint AS deleted_count
            FROM deleted
            GROUP BY action
            ORDER BY action
            """
        ),
        {
            "run_id": run.id,
            "project_id": run.project_id,
            "tenant_id": run.tenant_id,
            "compactable_actions": compactable_actions,
        },
    ).all()
    by_action = {str(row.action): int(row.deleted_count or 0) for row in rows}
    return {
        "mode": mode,
        "retained_actions": sorted(retain_actions),
        "compacted_actions": compactable_actions,
        "deleted_by_action": by_action,
        "deleted_count": sum(by_action.values()),
    }


def _empty_compaction(policy: dict[str, Any]) -> dict[str, Any]:
    return {
        "mode": str(policy.get("mode") or "aggregate_first"),
        "retained_actions": sorted(policy.get("retain_actions") or []),
        "compacted_actions": [],
        "deleted_by_action": {},
        "deleted_count": 0,
    }


def prune_moot_review_candidates(
    session: Session,
    *,
    run: EntityResolutionRun,
) -> dict[str, Any]:
    """Drop review candidates that a later decision or merge already answered.

    Review candidates are retained by design -- they are the human queue -- and
    compaction is scoped to a single ``run_id``, so nothing ever revisits one
    parked by an earlier run. A pair sent to review therefore stays in the queue
    after a later pass decides it, and after a merge archives an endpoint and
    makes the question meaningless. On the archive project that left 2.68M review
    rows of which only 912k were still open: 1.24M had a decision on the same
    pair and 750k had an archived endpoint.

    That is not merely stale UI. The queue is what an LLM judge adjudicates, so
    every moot row is a pair the judge is paid to answer twice.

    Three ways a row can already be answered:

    - a settled decision on the same pair;
    - an archived endpoint, because a merge made the question meaningless;
    - a settled decision between the two endpoints' *canonical* entities, which
      is the transitive case: if X merged into A, Y merged into B, and A was
      decided against B, then X against Y carries no new question. Resolving
      through memberships is what turns one decision into every pair it
      implies, instead of re-asking the pair once per member.

    Only rows whose answer already exists elsewhere are removed. A candidate is
    derived data -- the decision it duplicates is the record, and the entity
    archive is the record of the merge -- so nothing unique is lost, and the
    genuinely open pairs are left exactly as they are.

    Nothing new is written. The transitive case prunes queue rows rather than
    minting derived decisions, so a merge later found to be wrong invalidates
    nothing that has to be hunted down: the pairs are simply re-proposed, and
    the decisions that did the implying are still the only records.
    """

    rows = session.execute(
        text(
            f"""
            WITH member_canonical AS MATERIALIZED (
                SELECT membership.member_entity_id, membership.canonical_entity_id
                FROM entity_graph_revision_memberships membership
                WHERE membership.revision_id = :active_revision_id
                  AND membership.canonical_entity_id IS NOT NULL
            ),
            settled_components AS MATERIALIZED (
                SELECT DISTINCT
                    LEAST(
                        COALESCE(source_map.canonical_entity_id, decision.source_entity_id),
                        COALESCE(candidate_map.canonical_entity_id, decision.candidate_entity_id)
                    ) AS low_entity_id,
                    GREATEST(
                        COALESCE(source_map.canonical_entity_id, decision.source_entity_id),
                        COALESCE(candidate_map.canonical_entity_id, decision.candidate_entity_id)
                    ) AS high_entity_id
                FROM entity_resolution_decisions decision
                LEFT JOIN member_canonical source_map
                  ON source_map.member_entity_id = decision.source_entity_id
                LEFT JOIN member_canonical candidate_map
                  ON candidate_map.member_entity_id = decision.candidate_entity_id
                WHERE decision.project_id = :project_id
                  AND ((:tenant_id IS NULL AND decision.tenant_id IS NULL)
                       OR decision.tenant_id = :tenant_id)
                  AND decision.entity_type_name = :entity_type_name
                  AND decision.status IN ('accepted', 'rejected')
                  AND decision.source_entity_id IS NOT NULL
                  AND decision.candidate_entity_id IS NOT NULL
            ),
            -- Each candidate's component key computed once, so the settled set
            -- can be hash-joined. Recomputing LEAST/GREATEST inside a
            -- correlated EXISTS made this unindexable and too slow to finish
            -- on a large table.
            scoped AS MATERIALIZED (
                SELECT candidate.id,
                       (settled.pair_key IS NOT NULL) AS same_pair_decided,
                       (source_entity.archived_at IS NOT NULL
                        OR candidate_entity.archived_at IS NOT NULL) AS endpoint_archived,
                       LEAST(
                           COALESCE(source_map.canonical_entity_id,
                                    candidate.source_entity_id),
                           COALESCE(target_map.canonical_entity_id,
                                    candidate.candidate_entity_id)
                       ) AS low_entity_id,
                       GREATEST(
                           COALESCE(source_map.canonical_entity_id,
                                    candidate.source_entity_id),
                           COALESCE(target_map.canonical_entity_id,
                                    candidate.candidate_entity_id)
                       ) AS high_entity_id
                FROM entity_resolution_candidates candidate
                LEFT JOIN entities source_entity
                  ON source_entity.id = candidate.source_entity_id
                LEFT JOIN entities candidate_entity
                  ON candidate_entity.id = candidate.candidate_entity_id
                LEFT JOIN member_canonical source_map
                  ON source_map.member_entity_id = candidate.source_entity_id
                LEFT JOIN member_canonical target_map
                  ON target_map.member_entity_id = candidate.candidate_entity_id
                LEFT JOIN LATERAL (
                    SELECT decision.pair_key
                    FROM entity_resolution_decisions decision
                    WHERE decision.project_id = candidate.project_id
                      AND decision.pair_key = candidate.pair_key
                      AND decision.entity_type_name = candidate.entity_type_name
                      AND decision.status IN ('accepted', 'rejected')
                      AND ((:tenant_id IS NULL AND decision.tenant_id IS NULL)
                           OR decision.tenant_id = :tenant_id)
                      AND {
                same_scope_sql(
                    "decision.project_branch_id",
                    "candidate.project_branch_id",
                    left_table="entity_resolution_decisions",
                    right_table="entity_resolution_candidates",
                )
            }
                    LIMIT 1
                ) settled ON TRUE
                WHERE candidate.project_id = :project_id
                  AND ((:tenant_id IS NULL AND candidate.tenant_id IS NULL)
                       OR candidate.tenant_id = :tenant_id)
                  AND candidate.entity_type_name = :entity_type_name
                  AND candidate.action = :review_action
            ),
            moot AS (
                SELECT scoped.id,
                       CASE
                           WHEN scoped.same_pair_decided THEN 'already_decided'
                           WHEN scoped.endpoint_archived THEN 'endpoint_archived'
                           ELSE 'settled_between_components'
                       END AS reason
                FROM scoped
                LEFT JOIN settled_components
                  ON settled_components.low_entity_id = scoped.low_entity_id
                 AND settled_components.high_entity_id = scoped.high_entity_id
                WHERE scoped.same_pair_decided
                   OR scoped.endpoint_archived
                   OR settled_components.low_entity_id IS NOT NULL
            ),
            deleted AS (
                DELETE FROM entity_resolution_candidates candidate
                USING moot
                WHERE candidate.id = moot.id
                RETURNING moot.reason
            )
            SELECT reason, count(*)::bigint AS pruned_count
            FROM deleted GROUP BY reason ORDER BY reason
            """
        ),
        {
            "project_id": run.project_id,
            "tenant_id": run.tenant_id,
            "entity_type_name": run.entity_type_name,
            "review_action": RESOLUTION_CANDIDATE_REVIEW,
            "active_revision_id": active_entity_graph_revision_pointer(
                session, project_id=run.project_id
            ),
        },
    ).all()
    by_reason = {str(row.reason): int(row.pruned_count or 0) for row in rows}
    return {
        "pruned_by_reason": by_reason,
        "pruned_count": sum(by_reason.values()),
    }


def dedupe_review_candidate_rows(
    session: Session,
    *,
    run: EntityResolutionRun,
) -> dict[str, Any]:
    """Keep one review row per pair instead of one per run that re-proposed it.

    A review candidate settles nothing, so every subsequent pass re-proposes the
    same pair and writes another row. Across 397 runs on the archive project that
    turned 39,319 distinct pairs into 765,085 rows -- some pairs repeated more
    than 100 times -- and 20,194 uncertain pairs into 439,603 rows.

    The consequences are not cosmetic. The queue a human or an LLM judge works
    from is 20x its real size, so a reviewer sees the same question over and
    over; any per-row cost is multiplied 20x; and any statistic computed over
    rows is wrong in a way that looks authoritative. A degree measure over rows
    made one name look ambiguous against 954 others when it was a handful of
    pairs counted many times.

    The newest row per pair is kept: it carries the most recent scoring
    evidence. Older rows for the same pair hold nothing the newest does not,
    and the decision -- when one is eventually made -- is keyed on the pair,
    not on the row.
    """

    rows = session.execute(
        text(
            """
            WITH ranked AS (
                SELECT candidate.id,
                       row_number() OVER (
                           PARTITION BY candidate.pair_key,
                                        candidate.entity_type_name,
                                        candidate.project_branch_id
                           ORDER BY candidate.created_at DESC, candidate.id DESC
                       ) AS recency
                FROM entity_resolution_candidates candidate
                WHERE candidate.project_id = :project_id
                  AND ((:tenant_id IS NULL AND candidate.tenant_id IS NULL)
                       OR candidate.tenant_id = :tenant_id)
                  AND candidate.entity_type_name = :entity_type_name
                  AND candidate.action = :review_action
            ),
            deleted AS (
                DELETE FROM entity_resolution_candidates candidate
                USING ranked
                WHERE candidate.id = ranked.id
                  AND ranked.recency > 1
                RETURNING candidate.id
            )
            SELECT count(*)::bigint AS deduped_count FROM deleted
            """
        ),
        {
            "project_id": run.project_id,
            "tenant_id": run.tenant_id,
            "entity_type_name": run.entity_type_name,
            "review_action": RESOLUTION_CANDIDATE_REVIEW,
        },
    ).one()
    return {"deduped_count": int(rows.deduped_count or 0)}


__all__ = [
    "compact_resolution_candidates",
    "dedupe_review_candidate_rows",
    "prune_moot_review_candidates",
]
