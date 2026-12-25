"""Single-namespace hard-identifier candidate generation."""

from __future__ import annotations

import uuid
from collections import Counter
from typing import TYPE_CHECKING

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import (
    branch_resource_overlay_predicate_sql,
    branch_scope_sql_params,
)
from backend.core.ontology.branch_visibility import branch_owned_sql, main_owned_sql
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_AUTO_MERGE,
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

if TYPE_CHECKING:
    from backend.modules.ontology.identity_resolution.runs.progress import (
        ResolutionRunProgress,
    )


_CANDIDATE_STREAM_BATCH_SIZE = 1_000
_VISIBLE_CLAIM_BRANCH_SQL = f"""(
    (
        :current_project_branch_id IS NULL
        AND {main_owned_sql("claim", table="entity_identifier_claims")}
    )
    OR (
        :current_project_branch_id IS NOT NULL
        AND (
            {main_owned_sql("claim", table="entity_identifier_claims")}
            OR {
    branch_owned_sql("claim", param="current_project_branch_id", table="entity_identifier_claims")
}
        )
    )
)"""

_SINGLE_HARD_IDENTIFIER_CANDIDATES_SQL = f"""
WITH duplicate_claims AS (
    SELECT DISTINCT
        claim.namespace_name,
        claim.normalized_value,
        claim.entity_id,
        entity.mention_count,
        cardinality(coalesce(entity.source_documents, ARRAY[]::varchar[])) AS source_document_count,
        entity.created_at
    FROM entity_identifier_claims AS claim
    JOIN entities AS entity ON entity.id = claim.entity_id
    WHERE claim.project_id = :project_id
      AND (:entity_type_name = '*' OR claim.entity_type_name = :entity_type_name)
      AND claim.namespace_name = :namespace
      AND claim.revoked_at IS NULL
      AND {_VISIBLE_CLAIM_BRANCH_SQL}
      AND entity.project_id = :project_id
      AND {branch_resource_overlay_predicate_sql("entity", resource_kind="entity")}
      AND (:entity_type_name = '*' OR entity.entity_type = :entity_type_name)
      AND entity.archived_at IS NULL
      AND ((:tenant_id IS NULL AND claim.tenant_id IS NULL) OR claim.tenant_id = :tenant_id)
      AND ((:tenant_id IS NULL AND entity.tenant_id IS NULL) OR entity.tenant_id = :tenant_id)
),
ranked_claims AS (
    SELECT
        namespace_name,
        normalized_value,
        entity_id,
        first_value(entity_id) OVER (
            PARTITION BY namespace_name, normalized_value
            ORDER BY
                coalesce(mention_count, 0) DESC,
                source_document_count DESC,
                created_at ASC,
                entity_id::text ASC
        ) AS keeper_id,
        count(*) OVER (PARTITION BY namespace_name, normalized_value) AS block_size
    FROM duplicate_claims
),
duplicate_blocks AS (
    SELECT
        namespace_name,
        normalized_value,
        entity_id,
        keeper_id,
        block_size
    FROM ranked_claims
    WHERE block_size > 1
),
candidate_pairs AS (
    SELECT
        namespace_name,
        normalized_value,
        keeper_id AS source_entity_id,
        entity_id AS candidate_entity_id,
        block_size
    FROM duplicate_blocks
    WHERE entity_id <> keeper_id
)
SELECT
    namespace_name,
    normalized_value,
    source_entity_id,
    candidate_entity_id,
    block_size
FROM candidate_pairs
ORDER BY namespace_name, normalized_value, source_entity_id::text, candidate_entity_id::text
"""

_SINGLE_HARD_IDENTIFIER_AGGREGATE_SQL = f"""
WITH duplicate_claims AS (
    SELECT
        claim.namespace_name,
        claim.normalized_value,
        count(DISTINCT claim.entity_id)::bigint AS entity_count
    FROM entity_identifier_claims AS claim
    WHERE claim.project_id = :project_id
      AND (:entity_type_name = '*' OR claim.entity_type_name = :entity_type_name)
      AND claim.namespace_name = :namespace
      AND claim.revoked_at IS NULL
      AND {_VISIBLE_CLAIM_BRANCH_SQL}
      AND ((:tenant_id IS NULL AND claim.tenant_id IS NULL) OR claim.tenant_id = :tenant_id)
      AND claim.entity_id IS NOT NULL
    GROUP BY claim.namespace_name, claim.normalized_value
    HAVING count(DISTINCT claim.entity_id) > 1
)
SELECT
    count(*)::bigint AS identifier_blocks,
    coalesce(sum(entity_count - 1), 0)::bigint AS candidate_pairs,
    coalesce(max(entity_count), 0)::bigint AS largest_identifier_block,
    coalesce(sum(entity_count), 0)::bigint AS duplicate_entities_loaded
FROM duplicate_claims
"""


def single_hard_identifier_candidates_from_db(
    session: Session,
    *,
    run: EntityResolutionRun,
    contract: EntityResolutionContract,
    namespace: str,
    pair_actions: dict[str, str],
    persist_candidates: bool,
    progress: ResolutionRunProgress | None = None,
) -> CandidateBuildResult:
    """Build single-namespace hard-ID pairs without loading entity rows."""

    if not persist_candidates and not pair_actions:
        aggregate = _single_hard_identifier_aggregate(
            session,
            run=run,
            contract=contract,
            namespace=namespace,
        )
        if int(aggregate["candidate_pairs"] or 0) == 0:
            return CandidateBuildResult(
                candidates=[],
                stats=_empty_stats(persist_candidates=persist_candidates),
            )
        return CandidateBuildResult(
            candidates=[],
            stats={
                **aggregate,
                "auto_merge": int(aggregate["candidate_pairs"] or 0),
                "cannot_link": 0,
                "stored_candidates": 0,
                "auto_merge_hard_identifier_conflicts": 0,
                "blocked_hard_identifier_conflicts": 0,
                "candidate_pairs_truncated": False,
                "conflict_blocks_truncated": 0,
                "source": "sql_grouped_claims",
                "implementation": "sql_aggregate_preflight",
                "candidate_persistence": candidate_persistence_label(
                    persist_candidates=persist_candidates,
                    stored_count=0,
                    generated_count=int(aggregate["candidate_pairs"] or 0),
                ),
            },
        )

    rows = session.execute(
        text(_SINGLE_HARD_IDENTIFIER_CANDIDATES_SQL).execution_options(
            stream_results=True,
            yield_per=_CANDIDATE_STREAM_BATCH_SIZE,
        ),
        {
            "tenant_id": run.tenant_id,
            "project_id": run.project_id,
            "entity_type_name": contract.entity_type_name,
            "namespace": namespace,
            **branch_scope_sql_params(),
        },
    )

    candidates: list[EntityResolutionCandidate] = []
    duplicate_entity_ids: set[uuid.UUID] = set()
    identifier_block_count = 0
    last_identifier_block: tuple[str, str] | None = None
    largest_identifier_block = 0
    action_counts: Counter[str] = Counter()
    scanned_rows = 0
    try:
        for row in rows:
            scanned_rows += 1
            if progress is not None and scanned_rows % _CANDIDATE_STREAM_BATCH_SIZE == 0:
                progress.checkpoint()
            source_id = _coerce_uuid(row.source_entity_id)
            candidate_id = _coerce_uuid(row.candidate_entity_id)
            key = pair_key(source_id, candidate_id)
            if _pair_already_claimed(pair_actions, key, RESOLUTION_CANDIDATE_AUTO_MERGE):
                continue
            normalized_value = str(row.normalized_value)
            namespace_name = str(row.namespace_name)
            block_size = int(row.block_size or 0)
            identifier_block = (namespace_name, normalized_value)
            if identifier_block != last_identifier_block:
                identifier_block_count += 1
                last_identifier_block = identifier_block
            largest_identifier_block = max(largest_identifier_block, block_size)
            duplicate_entity_ids.add(source_id)
            duplicate_entity_ids.add(candidate_id)
            action_counts[RESOLUTION_CANDIDATE_AUTO_MERGE] += 1
            pair_actions[key] = RESOLUTION_CANDIDATE_AUTO_MERGE
            candidates.append(
                _new_candidate(
                    run=run,
                    contract=contract,
                    pair=key,
                    source_entity_id=source_id,
                    candidate_entity_id=candidate_id,
                    source_kind="hard_identifier",
                    score=1.0,
                    action=RESOLUTION_CANDIDATE_AUTO_MERGE,
                    explanation=(f"Matching hard identifier {namespace_name}={normalized_value}."),
                    evidence={
                        "namespace": namespace_name,
                        "normalized_value": normalized_value,
                        "conflicts": [],
                    },
                )
            )
    finally:
        rows.close()

    if scanned_rows == 0:
        return CandidateBuildResult(
            candidates=[],
            stats=_empty_stats(persist_candidates=persist_candidates),
        )

    stored_candidates = 0
    if persist_candidates and should_persist_decision_candidate(
        contract,
        RESOLUTION_CANDIDATE_AUTO_MERGE,
    ):
        for start in range(0, len(candidates), _CANDIDATE_STREAM_BATCH_SIZE):
            persisted, _dropped_retired = persist_candidates_tolerating_retirement(
                session,
                candidates=candidates[start : start + _CANDIDATE_STREAM_BATCH_SIZE],
                run_id=run.id,
            )
            stored_candidates += len(persisted)
    return CandidateBuildResult(
        candidates=candidates,
        stats={
            "candidate_pairs": sum(action_counts.values()),
            "identifier_blocks": identifier_block_count,
            "largest_identifier_block": largest_identifier_block,
            "duplicate_entities_loaded": len(duplicate_entity_ids),
            "auto_merge": action_counts.get(RESOLUTION_CANDIDATE_AUTO_MERGE, 0),
            "cannot_link": 0,
            "stored_candidates": stored_candidates,
            "auto_merge_hard_identifier_conflicts": 0,
            "blocked_hard_identifier_conflicts": 0,
            "candidate_pairs_truncated": False,
            "conflict_blocks_truncated": 0,
            "source": "sql_grouped_claims",
            "implementation": "sql_ranked_pairs",
            "candidate_persistence": candidate_persistence_label(
                persist_candidates=persist_candidates,
                stored_count=stored_candidates,
                generated_count=len(candidates),
            ),
        },
    )


def _coerce_uuid(value: object) -> uuid.UUID:
    if isinstance(value, uuid.UUID):
        return value
    return uuid.UUID(str(value))


def _single_hard_identifier_aggregate(
    session: Session,
    *,
    run: EntityResolutionRun,
    contract: EntityResolutionContract,
    namespace: str,
) -> dict[str, int]:
    row = session.execute(
        text(_SINGLE_HARD_IDENTIFIER_AGGREGATE_SQL),
        {
            "tenant_id": run.tenant_id,
            "project_id": run.project_id,
            "entity_type_name": contract.entity_type_name,
            "namespace": namespace,
            **branch_scope_sql_params(),
        },
    ).one()
    return {
        "candidate_pairs": int(row.candidate_pairs or 0),
        "identifier_blocks": int(row.identifier_blocks or 0),
        "largest_identifier_block": int(row.largest_identifier_block or 0),
        "duplicate_entities_loaded": int(row.duplicate_entities_loaded or 0),
    }


def _empty_stats(*, persist_candidates: bool) -> dict[str, object]:
    return {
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
        "implementation": "sql_ranked_pairs",
        "candidate_persistence": candidate_persistence_label(
            persist_candidates=persist_candidates,
            stored_count=0,
            generated_count=0,
        ),
    }
