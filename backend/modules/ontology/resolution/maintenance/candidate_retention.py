"""Retention helpers for non-authoritative resolution review candidates."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlmodel import Session


@dataclass(frozen=True)
class ResolutionCandidatePruneResult:
    candidate_rows: int
    rows_pruned: int
    batches: int
    decision_linked_review_rows: int
    policy_retained_review_rows: int
    dry_run: bool


@dataclass(frozen=True)
class StaleResolutionCandidatePruneResult:
    candidate_rows: int
    rows_pruned: int
    batches: int
    inactive_contract_non_review_rows: int
    active_policy_unretained_non_review_rows: int
    dry_run: bool


def stale_resolution_candidate_summary(
    session: Session,
    *,
    tenant_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
) -> dict[str, int]:
    """Count stale retained candidate pairs that aggregate-first policy can prune."""

    params = _stale_candidate_params(
        tenant_id=tenant_id,
        project_id=project_id,
        batch_size=1,
    )
    row = session.execute(text(_STALE_RESOLUTION_CANDIDATE_COUNT_SQL), params).one()
    return {
        "stale_non_review_rows": int(row.candidate_rows or 0),
        "inactive_contract_non_review_rows": int(
            row.inactive_contract_non_review_rows or 0
        ),
        "active_policy_unretained_non_review_rows": int(
            row.active_policy_unretained_non_review_rows or 0
        ),
    }


def prune_stale_resolution_candidates(
    session: Session,
    *,
    tenant_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    dry_run: bool = False,
    batch_size: int = 50_000,
    max_batches: int | None = None,
) -> StaleResolutionCandidatePruneResult:
    """Delete stale non-review candidates no active aggregate-first policy retains."""

    normalized_batch_size = max(1, int(batch_size))
    params = _stale_candidate_params(
        tenant_id=tenant_id,
        project_id=project_id,
        batch_size=normalized_batch_size,
    )
    counts = session.execute(text(_STALE_RESOLUTION_CANDIDATE_COUNT_SQL), params).one()
    candidate_rows = int(counts.candidate_rows or 0)
    inactive_contract_non_review_rows = int(
        counts.inactive_contract_non_review_rows or 0
    )
    active_policy_unretained_non_review_rows = int(
        counts.active_policy_unretained_non_review_rows or 0
    )
    if dry_run or candidate_rows == 0:
        return StaleResolutionCandidatePruneResult(
            candidate_rows=candidate_rows,
            rows_pruned=0,
            batches=0,
            inactive_contract_non_review_rows=inactive_contract_non_review_rows,
            active_policy_unretained_non_review_rows=(
                active_policy_unretained_non_review_rows
            ),
            dry_run=dry_run,
        )

    rows_pruned = 0
    batches = 0
    while max_batches is None or batches < max_batches:
        pruned = session.execute(text(_STALE_RESOLUTION_CANDIDATE_DELETE_SQL), params).one()
        batch_rows = int(pruned.rows_pruned or 0)
        if batch_rows == 0:
            break
        rows_pruned += batch_rows
        batches += 1
        if batch_rows < normalized_batch_size:
            break
    return StaleResolutionCandidatePruneResult(
        candidate_rows=candidate_rows,
        rows_pruned=rows_pruned,
        batches=batches,
        inactive_contract_non_review_rows=inactive_contract_non_review_rows,
        active_policy_unretained_non_review_rows=(
            active_policy_unretained_non_review_rows
        ),
        dry_run=False,
    )


def prune_unretained_review_candidates(
    session: Session,
    *,
    tenant_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    dry_run: bool = False,
    batch_size: int = 50_000,
    max_batches: int | None = None,
) -> ResolutionCandidatePruneResult:
    """Delete unlinked sampled-review candidates when the active contract disallows them."""

    normalized_batch_size = max(1, int(batch_size))
    params = {
        "tenant_id": tenant_id,
        "tenant_filter_enabled": tenant_id is not None,
        "project_id": project_id,
        "project_filter_enabled": project_id is not None,
        "batch_size": normalized_batch_size,
    }
    counts = session.execute(text(_UNRETAINED_REVIEW_CANDIDATE_COUNT_SQL), params).one()
    candidate_rows = int(counts.candidate_rows or 0)
    decision_linked_review_rows = int(counts.decision_linked_review_rows or 0)
    policy_retained_review_rows = int(counts.policy_retained_review_rows or 0)
    if dry_run or candidate_rows == 0:
        return ResolutionCandidatePruneResult(
            candidate_rows=candidate_rows,
            rows_pruned=0,
            batches=0,
            decision_linked_review_rows=decision_linked_review_rows,
            policy_retained_review_rows=policy_retained_review_rows,
            dry_run=dry_run,
        )

    rows_pruned = 0
    batches = 0
    while max_batches is None or batches < max_batches:
        pruned = session.execute(text(_UNRETAINED_REVIEW_CANDIDATE_DELETE_SQL), params).one()
        batch_rows = int(pruned.rows_pruned or 0)
        if batch_rows == 0:
            break
        rows_pruned += batch_rows
        batches += 1
        if batch_rows < normalized_batch_size:
            break
    return ResolutionCandidatePruneResult(
        candidate_rows=candidate_rows,
        rows_pruned=rows_pruned,
        batches=batches,
        decision_linked_review_rows=decision_linked_review_rows,
        policy_retained_review_rows=policy_retained_review_rows,
        dry_run=False,
    )


def _stale_candidate_params(
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    batch_size: int,
) -> dict[str, object]:
    return {
        "tenant_id": tenant_id,
        "tenant_filter_enabled": tenant_id is not None,
        "project_id": project_id,
        "project_filter_enabled": project_id is not None,
        "batch_size": batch_size,
    }


_LATEST_CONTRACTS_SQL = """
    SELECT
        contract.tenant_id,
        contract.project_id,
        contract.entity_type_name,
        contract.candidate_storage_policy,
        row_number() OVER (
            PARTITION BY
                contract.tenant_id,
                contract.project_id,
                contract.entity_type_name
            ORDER BY contract.version DESC, contract.id DESC
        ) AS row_number
    FROM entity_resolution_contracts contract
    WHERE contract.enabled IS TRUE
      AND contract.project_id IS NOT NULL
      AND (:project_filter_enabled IS FALSE OR contract.project_id = :project_id)
      AND (
        :tenant_filter_enabled IS FALSE
        OR (
            (:tenant_id IS NULL AND contract.tenant_id IS NULL)
            OR contract.tenant_id = :tenant_id
        )
      )
    """

_REVIEW_CANDIDATE_FILTER_SQL = """
    candidate.action = 'review'
    AND candidate.source_kind IN (
        'splink',
        'splink_sample',
        'calibrated_sample',
        'heuristic_sample'
    )
    AND (:project_filter_enabled IS FALSE OR candidate.project_id = :project_id)
    AND (
        :tenant_filter_enabled IS FALSE
        OR (
            (:tenant_id IS NULL AND candidate.tenant_id IS NULL)
            OR candidate.tenant_id = :tenant_id
        )
    )
    """

_POLICY_RETAINS_REVIEW_SQL = """
    COALESCE((contract.candidate_storage_policy ->> 'retain_decision_candidates')::boolean, false)
    OR (
        contract.candidate_storage_policy ? 'retain_actions'
        AND contract.candidate_storage_policy -> 'retain_actions' ? 'review'
    )
    OR (
        contract.candidate_storage_policy ? 'persist_actions'
        AND contract.candidate_storage_policy -> 'persist_actions' ? 'review'
    )
    OR (
        NOT (contract.candidate_storage_policy ? 'retain_actions')
        AND NOT (contract.candidate_storage_policy ? 'persist_actions')
        AND COALESCE(
            (contract.candidate_storage_policy ->> 'persist_review_samples')::boolean,
            true
        )
    )
    """

_STALE_RESOLUTION_CANDIDATE_SCOPE_SQL = """
    SELECT
        candidate.id,
        CASE
            WHEN contract.enabled IS FALSE
                 AND candidate.action <> 'review'
                THEN 'inactive_contract_non_review'
            WHEN contract.enabled IS TRUE
                 AND COALESCE(
                    contract.candidate_storage_policy ->> 'mode',
                    'aggregate_first'
                 ) = 'aggregate_first'
                 AND candidate.action IN ('auto_merge', 'cannot_link')
                 AND COALESCE(
                    (
                        contract.candidate_storage_policy
                        ->> 'retain_decision_candidates'
                    )::boolean,
                    false
                 ) IS FALSE
                 AND NOT (
                    contract.candidate_storage_policy ? 'retain_actions'
                    AND contract.candidate_storage_policy
                        -> 'retain_actions' ? candidate.action
                 )
                THEN 'active_policy_unretained_non_review'
            ELSE NULL
        END AS stale_reason
    FROM entity_resolution_candidates candidate
    JOIN entity_resolution_contracts contract
      ON contract.id = candidate.contract_id
    WHERE (:project_filter_enabled IS FALSE OR candidate.project_id = :project_id)
      AND (
        :tenant_filter_enabled IS FALSE
        OR (
            (:tenant_id IS NULL AND candidate.tenant_id IS NULL)
            OR candidate.tenant_id = :tenant_id
        )
      )
"""

_STALE_RESOLUTION_CANDIDATE_COUNT_SQL = f"""
    WITH stale_candidates AS (
        {_STALE_RESOLUTION_CANDIDATE_SCOPE_SQL}
    )
    SELECT
        count(*) FILTER (WHERE stale_reason IS NOT NULL)::bigint AS candidate_rows,
        count(*) FILTER (
            WHERE stale_reason = 'inactive_contract_non_review'
        )::bigint AS inactive_contract_non_review_rows,
        count(*) FILTER (
            WHERE stale_reason = 'active_policy_unretained_non_review'
        )::bigint AS active_policy_unretained_non_review_rows
    FROM stale_candidates
"""

_STALE_RESOLUTION_CANDIDATE_DELETE_SQL = f"""
    WITH stale_candidates AS (
        {_STALE_RESOLUTION_CANDIDATE_SCOPE_SQL}
    ),
    deletable AS (
        SELECT id
        FROM stale_candidates
        WHERE stale_reason IS NOT NULL
        ORDER BY id
        LIMIT :batch_size
    ),
    deleted AS (
        DELETE FROM entity_resolution_candidates candidate
        USING deletable
        WHERE candidate.id = deletable.id
        RETURNING 1
    )
    SELECT count(*)::bigint AS rows_pruned
    FROM deleted
"""

_UNRETAINED_REVIEW_CANDIDATE_COUNT_SQL = "\n".join(
    (
        """
    WITH latest_contracts AS (
    """,
        _LATEST_CONTRACTS_SQL,
        """
    ),
    active_contracts AS (
        SELECT tenant_id, project_id, entity_type_name, candidate_storage_policy
        FROM latest_contracts contract
        WHERE row_number = 1
    ),
    review_candidates AS (
        SELECT candidate.id, candidate.decision_id, (
    """,
        _POLICY_RETAINS_REVIEW_SQL,
        """
        ) AS retained_by_policy
        FROM entity_resolution_candidates candidate
        JOIN active_contracts contract
          ON contract.project_id = candidate.project_id
         AND contract.entity_type_name = candidate.entity_type_name
         AND (
            (contract.tenant_id IS NULL AND candidate.tenant_id IS NULL)
            OR contract.tenant_id = candidate.tenant_id
         )
        WHERE
    """,
        _REVIEW_CANDIDATE_FILTER_SQL,
        """
    )
    SELECT
        count(*) FILTER (
            WHERE decision_id IS NULL AND retained_by_policy IS FALSE
        )::bigint AS candidate_rows,
        count(*) FILTER (WHERE decision_id IS NOT NULL)::bigint AS decision_linked_review_rows,
        count(*) FILTER (
            WHERE decision_id IS NULL AND retained_by_policy IS TRUE
        )::bigint AS policy_retained_review_rows
    FROM review_candidates
    """,
    )
)

_UNRETAINED_REVIEW_CANDIDATE_DELETE_SQL = "\n".join(
    (
        """
    WITH latest_contracts AS (
    """,
        _LATEST_CONTRACTS_SQL,
        """
    ),
    active_contracts AS (
        SELECT tenant_id, project_id, entity_type_name, candidate_storage_policy
        FROM latest_contracts contract
        WHERE row_number = 1
    ),
    deletable AS (
        SELECT candidate.id
        FROM entity_resolution_candidates candidate
        JOIN active_contracts contract
          ON contract.project_id = candidate.project_id
         AND contract.entity_type_name = candidate.entity_type_name
         AND (
            (contract.tenant_id IS NULL AND candidate.tenant_id IS NULL)
            OR contract.tenant_id = candidate.tenant_id
         )
        WHERE
    """,
        _REVIEW_CANDIDATE_FILTER_SQL,
        """
          AND candidate.decision_id IS NULL
          AND (
    """,
        _POLICY_RETAINS_REVIEW_SQL,
        """
          ) IS FALSE
        ORDER BY candidate.id
        LIMIT :batch_size
    ),
    deleted AS (
        DELETE FROM entity_resolution_candidates candidate
        USING deletable
        WHERE candidate.id = deletable.id
        RETURNING 1
    )
    SELECT count(*)::bigint AS rows_pruned
    FROM deleted
    """,
    )
)


__all__ = [
    "ResolutionCandidatePruneResult",
    "StaleResolutionCandidatePruneResult",
    "prune_stale_resolution_candidates",
    "prune_unretained_review_candidates",
    "stale_resolution_candidate_summary",
]
