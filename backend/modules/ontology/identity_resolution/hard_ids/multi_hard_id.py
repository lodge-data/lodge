"""Multi-namespace hard-identifier candidate generation."""

from __future__ import annotations

import uuid
from collections import Counter
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import (
    branch_overlay_predicate_sql,
    branch_resource_overlay_predicate_sql,
    branch_scope_sql_params,
)
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_AUTO_MERGE,
    RESOLUTION_CANDIDATE_CANNOT_LINK,
    EntityResolutionCandidate,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution.candidates.candidate_retention import (
    candidate_persistence_label,
    should_persist_decision_candidate,
)
from backend.modules.ontology.identity_resolution.candidates.candidates import (
    _new_candidate,
    _pair_already_claimed,
)
from backend.modules.ontology.identity_resolution.common import (
    persist_candidates_tolerating_retirement,
)
from backend.modules.ontology.identity_resolution.types import CandidateBuildResult, pair_key

MAX_PAIRWISE_CONFLICT_BLOCK_SIZE = 25

_DROP_HARD_ID_STAGES_SQL = """
DROP TABLE IF EXISTS identity_resolution_duplicate_claims_stage;
DROP TABLE IF EXISTS identity_resolution_identifier_blocks_stage;
DROP TABLE IF EXISTS identity_resolution_block_members_stage;
DROP TABLE IF EXISTS identity_resolution_ranked_members_stage;
DROP TABLE IF EXISTS identity_resolution_block_conflict_summary_stage;
"""

_DUPLICATE_CLAIMS_STAGE_SQL = f"""
CREATE TEMPORARY TABLE identity_resolution_duplicate_claims_stage
ON COMMIT DROP AS
SELECT DISTINCT
    claim.namespace_name,
    claim.normalized_value,
    claim.entity_id,
    entity.mention_count,
    cardinality(coalesce(entity.source_documents, ARRAY[]::varchar[]))
        AS source_document_count,
    entity.created_at
FROM entity_identifier_claims AS claim
JOIN entities AS entity ON entity.id = claim.entity_id
WHERE claim.project_id = :project_id
  AND (:entity_type_name = '*' OR claim.entity_type_name = :entity_type_name)
  AND claim.namespace_name = ANY(:hard_namespaces)
  AND claim.revoked_at IS NULL
  AND {branch_overlay_predicate_sql("claim", table="entity_identifier_claims")}
  AND entity.project_id = :project_id
  AND {branch_resource_overlay_predicate_sql("entity", resource_kind="entity")}
  AND (:entity_type_name = '*' OR entity.entity_type = :entity_type_name)
  AND entity.archived_at IS NULL
  AND ((:tenant_id IS NULL AND claim.tenant_id IS NULL) OR claim.tenant_id = :tenant_id)
  AND ((:tenant_id IS NULL AND entity.tenant_id IS NULL) OR entity.tenant_id = :tenant_id)
"""

_IDENTIFIER_BLOCKS_STAGE_SQL = """
CREATE TEMPORARY TABLE identity_resolution_identifier_blocks_stage
ON COMMIT DROP AS
SELECT
    namespace_name,
    normalized_value,
    count(DISTINCT entity_id)::integer AS block_size
FROM identity_resolution_duplicate_claims_stage
GROUP BY namespace_name, normalized_value
HAVING count(DISTINCT entity_id) > 1
"""

_BLOCK_MEMBERS_STAGE_SQL = """
CREATE TEMPORARY TABLE identity_resolution_block_members_stage
ON COMMIT DROP AS
SELECT
    block.namespace_name,
    block.normalized_value,
    block.block_size,
    claim.entity_id,
    claim.mention_count,
    claim.source_document_count,
    claim.created_at
FROM identity_resolution_identifier_blocks_stage block
JOIN identity_resolution_duplicate_claims_stage claim
  ON claim.namespace_name = block.namespace_name
 AND claim.normalized_value = block.normalized_value
"""

_RANKED_MEMBERS_STAGE_SQL = """
CREATE TEMPORARY TABLE identity_resolution_ranked_members_stage
ON COMMIT DROP AS
SELECT
    namespace_name,
    normalized_value,
    block_size,
    entity_id,
    first_value(entity_id) OVER (
        PARTITION BY namespace_name, normalized_value
        ORDER BY
            coalesce(mention_count, 0) DESC,
            source_document_count DESC,
            created_at ASC,
            entity_id::text ASC
    ) AS keeper_id
FROM identity_resolution_block_members_stage
"""

_BLOCK_CONFLICT_SUMMARY_STAGE_SQL = """
CREATE TEMPORARY TABLE identity_resolution_block_conflict_summary_stage
ON COMMIT DROP AS
WITH block_conflicts AS (
    SELECT
        member.namespace_name,
        member.normalized_value,
        other.namespace_name AS conflict_namespace,
        count(DISTINCT other.normalized_value)::integer AS distinct_value_count,
        (array_agg(DISTINCT other.normalized_value ORDER BY other.normalized_value))[1:20]
            AS distinct_values,
        count(DISTINCT other.entity_id)::integer AS claimed_entities
    FROM identity_resolution_block_members_stage member
    JOIN identity_resolution_duplicate_claims_stage other
      ON other.entity_id = member.entity_id
     AND other.namespace_name <> member.namespace_name
    GROUP BY member.namespace_name, member.normalized_value, other.namespace_name
    HAVING count(DISTINCT other.normalized_value) > 1
)
SELECT
    namespace_name,
    normalized_value,
    jsonb_agg(
        jsonb_build_object(
            'namespace', conflict_namespace,
            'distinct_value_count', distinct_value_count,
            'distinct_values', distinct_values,
            'claimed_entities', claimed_entities
        )
        ORDER BY conflict_namespace
    ) AS conflicts
FROM block_conflicts
GROUP BY namespace_name, normalized_value
"""

_MULTI_HARD_IDENTIFIER_CANDIDATES_SQL = """
WITH
pairwise_conflict_pairs AS (
    SELECT
        left_member.namespace_name,
        left_member.normalized_value,
        left_member.entity_id AS source_entity_id,
        right_member.entity_id AS candidate_entity_id,
        left_member.block_size,
        summary.conflicts,
        TRUE AS has_conflicts
    FROM identity_resolution_ranked_members_stage left_member
    JOIN identity_resolution_ranked_members_stage right_member
      ON right_member.namespace_name = left_member.namespace_name
     AND right_member.normalized_value = left_member.normalized_value
     AND left_member.entity_id::text < right_member.entity_id::text
    JOIN identity_resolution_block_conflict_summary_stage summary
      ON summary.namespace_name = left_member.namespace_name
     AND summary.normalized_value = left_member.normalized_value
    WHERE left_member.block_size <= :max_pairwise_conflict_block_size
),
keeper_pairs AS (
    SELECT
        member.namespace_name,
        member.normalized_value,
        member.keeper_id AS source_entity_id,
        member.entity_id AS candidate_entity_id,
        member.block_size,
        coalesce(summary.conflicts, '[]'::jsonb) AS conflicts,
        summary.conflicts IS NOT NULL AS has_conflicts
    FROM identity_resolution_ranked_members_stage member
    LEFT JOIN identity_resolution_block_conflict_summary_stage summary
      ON summary.namespace_name = member.namespace_name
     AND summary.normalized_value = member.normalized_value
    WHERE member.entity_id <> member.keeper_id
      AND (
        summary.conflicts IS NULL
        OR member.block_size > :max_pairwise_conflict_block_size
      )
),
candidate_pairs AS (
    SELECT * FROM pairwise_conflict_pairs
    UNION ALL
    SELECT * FROM keeper_pairs
),
candidate_stats AS (
    SELECT
        count(*)::integer AS identifier_block_count,
        coalesce(max(block_size), 0)::integer AS largest_identifier_block,
        coalesce(
            count(*) FILTER (
                WHERE summary.conflicts IS NOT NULL
                  AND block.block_size > :max_pairwise_conflict_block_size
            ),
            0
        )::integer AS conflict_blocks_truncated
    FROM identity_resolution_identifier_blocks_stage block
    LEFT JOIN identity_resolution_block_conflict_summary_stage summary
      ON summary.namespace_name = block.namespace_name
     AND summary.normalized_value = block.normalized_value
)
SELECT
    pair.namespace_name,
    pair.normalized_value,
    pair.source_entity_id,
    pair.candidate_entity_id,
    pair.block_size,
    pair.conflicts,
    pair.has_conflicts,
    stats.identifier_block_count,
    stats.largest_identifier_block,
    stats.conflict_blocks_truncated
FROM candidate_pairs pair
CROSS JOIN candidate_stats stats
"""

_STAGE_INDEX_SQL: tuple[str, ...] = (
    """
    CREATE INDEX identity_resolution_duplicate_claims_stage_block_idx
    ON identity_resolution_duplicate_claims_stage (
        namespace_name,
        normalized_value,
        entity_id
    )
    """,
    """
    CREATE INDEX identity_resolution_duplicate_claims_stage_entity_idx
    ON identity_resolution_duplicate_claims_stage (entity_id, namespace_name)
    """,
    """
    CREATE UNIQUE INDEX identity_resolution_identifier_blocks_stage_block_idx
    ON identity_resolution_identifier_blocks_stage (namespace_name, normalized_value)
    """,
    """
    CREATE INDEX identity_resolution_block_members_stage_block_idx
    ON identity_resolution_block_members_stage (
        namespace_name,
        normalized_value,
        entity_id
    )
    """,
    """
    CREATE INDEX identity_resolution_ranked_members_stage_block_idx
    ON identity_resolution_ranked_members_stage (
        namespace_name,
        normalized_value,
        entity_id
    )
    """,
    """
    CREATE UNIQUE INDEX identity_resolution_block_conflict_summary_stage_block_idx
    ON identity_resolution_block_conflict_summary_stage (namespace_name, normalized_value)
    """,
)


def multi_hard_identifier_candidates_from_db(
    session: Session,
    *,
    run: EntityResolutionRun,
    contract: EntityResolutionContract,
    hard_namespaces: set[str],
    pair_actions: dict[str, str],
    persist_candidates: bool,
) -> CandidateBuildResult:
    _prepare_hard_identifier_candidate_stages(
        session,
        run=run,
        contract=contract,
        hard_namespaces=hard_namespaces,
    )
    rows = session.execute(
        text(_MULTI_HARD_IDENTIFIER_CANDIDATES_SQL),
        {
            "max_pairwise_conflict_block_size": MAX_PAIRWISE_CONFLICT_BLOCK_SIZE,
        },
    ).all()
    if not rows:
        return _empty_result(persist_candidates=persist_candidates)

    candidates: list[EntityResolutionCandidate] = []
    persisted_candidates: list[EntityResolutionCandidate] = []
    duplicate_entity_ids: set[uuid.UUID] = set()
    action_counts: Counter[str] = Counter()
    identifier_blocks = int(rows[0].identifier_block_count or 0)
    largest_identifier_block = int(rows[0].largest_identifier_block or 0)
    conflict_blocks_truncated = int(rows[0].conflict_blocks_truncated or 0)
    for row in rows:
        source_id = _coerce_uuid(row.source_entity_id)
        candidate_id = _coerce_uuid(row.candidate_entity_id)
        has_conflicts = bool(row.has_conflicts)
        action = (
            RESOLUTION_CANDIDATE_CANNOT_LINK if has_conflicts else RESOLUTION_CANDIDATE_AUTO_MERGE
        )
        key = pair_key(source_id, candidate_id)
        if _pair_already_claimed(pair_actions, key, action):
            continue
        namespace_name = str(row.namespace_name)
        normalized_value = str(row.normalized_value)
        conflicts = _coerce_conflicts(row.conflicts)
        duplicate_entity_ids.add(source_id)
        duplicate_entity_ids.add(candidate_id)
        action_counts[action] += 1
        pair_actions[key] = action
        source_kind = "hard_identifier_conflict_block" if has_conflicts else "hard_identifier"
        explanation = (
            "Conflicting hard identifier claims prevent a safe merge."
            if has_conflicts
            else f"Matching hard identifier {namespace_name}={normalized_value}."
        )
        candidate = _new_candidate(
            run=run,
            contract=contract,
            pair=key,
            source_entity_id=source_id,
            candidate_entity_id=candidate_id,
            source_kind=source_kind,
            score=1.0,
            action=action,
            explanation=explanation,
            evidence={
                "namespace": namespace_name,
                "normalized_value": normalized_value,
                "conflicts": conflicts,
            },
        )
        candidates.append(candidate)
        if persist_candidates and should_persist_decision_candidate(contract, action):
            persisted_candidates.append(candidate)

    persisted_candidates, _dropped_retired = persist_candidates_tolerating_retirement(
        session, candidates=persisted_candidates, run_id=run.id
    )
    return CandidateBuildResult(
        candidates=candidates,
        stats={
            "candidate_pairs": sum(action_counts.values()),
            "identifier_blocks": identifier_blocks,
            "largest_identifier_block": largest_identifier_block,
            "duplicate_entities_loaded": len(duplicate_entity_ids),
            "auto_merge": action_counts.get(RESOLUTION_CANDIDATE_AUTO_MERGE, 0),
            "cannot_link": action_counts.get(RESOLUTION_CANDIDATE_CANNOT_LINK, 0),
            "stored_candidates": len(persisted_candidates),
            "auto_merge_hard_identifier_conflicts": 0,
            "blocked_hard_identifier_conflicts": action_counts.get(
                RESOLUTION_CANDIDATE_CANNOT_LINK,
                0,
            ),
            "candidate_pairs_truncated": conflict_blocks_truncated > 0,
            "conflict_blocks_truncated": conflict_blocks_truncated,
            "source": "sql_grouped_claims",
            "implementation": "sql_ranked_multi_namespace_pairs",
            "candidate_persistence": candidate_persistence_label(
                persist_candidates=persist_candidates,
                stored_count=len(persisted_candidates),
                generated_count=len(candidates),
            ),
        },
    )


def _prepare_hard_identifier_candidate_stages(
    session: Session,
    *,
    run: EntityResolutionRun,
    contract: EntityResolutionContract,
    hard_namespaces: set[str],
) -> None:
    params = {
        "tenant_id": run.tenant_id,
        "project_id": run.project_id,
        "entity_type_name": contract.entity_type_name,
        "hard_namespaces": sorted(hard_namespaces),
        **branch_scope_sql_params(),
    }
    session.execute(text(_DROP_HARD_ID_STAGES_SQL))
    session.execute(text(_DUPLICATE_CLAIMS_STAGE_SQL), params)
    session.execute(text(_STAGE_INDEX_SQL[0]))
    session.execute(text(_STAGE_INDEX_SQL[1]))
    session.execute(text("ANALYZE identity_resolution_duplicate_claims_stage"))
    session.execute(text(_IDENTIFIER_BLOCKS_STAGE_SQL))
    session.execute(text(_STAGE_INDEX_SQL[2]))
    session.execute(text("ANALYZE identity_resolution_identifier_blocks_stage"))
    session.execute(text(_BLOCK_MEMBERS_STAGE_SQL))
    session.execute(text(_STAGE_INDEX_SQL[3]))
    session.execute(text("ANALYZE identity_resolution_block_members_stage"))
    session.execute(text(_RANKED_MEMBERS_STAGE_SQL))
    session.execute(text(_STAGE_INDEX_SQL[4]))
    session.execute(text("ANALYZE identity_resolution_ranked_members_stage"))
    session.execute(text(_BLOCK_CONFLICT_SUMMARY_STAGE_SQL))
    session.execute(text(_STAGE_INDEX_SQL[5]))
    session.execute(text("ANALYZE identity_resolution_block_conflict_summary_stage"))


def _empty_result(*, persist_candidates: bool) -> CandidateBuildResult:
    return CandidateBuildResult(
        candidates=[],
        stats={
            "candidate_pairs": 0,
            "identifier_blocks": 0,
            "largest_identifier_block": 0,
            "auto_merge": 0,
            "cannot_link": 0,
            "stored_candidates": 0,
            "auto_merge_hard_identifier_conflicts": 0,
            "blocked_hard_identifier_conflicts": 0,
            "candidate_pairs_truncated": False,
            "conflict_blocks_truncated": 0,
            "source": "sql_grouped_claims",
            "implementation": "sql_ranked_multi_namespace_pairs",
            "candidate_persistence": candidate_persistence_label(
                persist_candidates=persist_candidates,
                stored_count=0,
                generated_count=0,
            ),
        },
    )


def _coerce_conflicts(value: Any) -> list[dict[str, object]]:
    if not value:
        return []
    return [dict(item) for item in value]


def _coerce_uuid(value: object) -> uuid.UUID:
    if isinstance(value, uuid.UUID):
        return value
    return uuid.UUID(str(value))


__all__ = ["multi_hard_identifier_candidates_from_db"]
