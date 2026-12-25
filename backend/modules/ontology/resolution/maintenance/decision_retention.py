"""Retention helpers for non-authoritative resolution review decisions."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlmodel import Session


@dataclass(frozen=True)
class ResolutionDecisionPruneResult:
    candidate_decisions: int
    decisions_pruned: int
    batches: int
    protected_review_decisions: int
    policy_retained_review_decisions: int
    dry_run: bool


def prune_unretained_review_decisions(
    session: Session,
    *,
    tenant_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    dry_run: bool = False,
    batch_size: int = 50_000,
    max_batches: int | None = None,
) -> ResolutionDecisionPruneResult:
    """Delete proposed sampled-review decisions when the active contract disallows them.

    Aggregate-first resolution runs keep review volume in run summaries and
    bounded QA samples. Proposed review decisions are optional UI state, not the
    authoritative merge/cannot-link ledger, so old unretained rows can be
    removed without changing the active entity graph.
    """

    normalized_batch_size = max(1, int(batch_size))
    params = {
        "tenant_id": tenant_id,
        "tenant_filter_enabled": tenant_id is not None,
        "project_id": project_id,
        "project_filter_enabled": project_id is not None,
        "batch_size": normalized_batch_size,
    }
    counts = session.execute(text(_UNRETAINED_REVIEW_DECISION_COUNT_SQL), params).one()
    candidate_decisions = int(counts.candidate_decisions or 0)
    protected_review_decisions = int(counts.protected_review_decisions or 0)
    policy_retained_review_decisions = int(counts.policy_retained_review_decisions or 0)
    if dry_run or candidate_decisions == 0:
        return ResolutionDecisionPruneResult(
            candidate_decisions=candidate_decisions,
            decisions_pruned=0,
            batches=0,
            protected_review_decisions=protected_review_decisions,
            policy_retained_review_decisions=policy_retained_review_decisions,
            dry_run=dry_run,
        )

    decisions_pruned = 0
    batches = 0
    while max_batches is None or batches < max_batches:
        pruned = session.execute(text(_UNRETAINED_REVIEW_DECISION_DELETE_SQL), params).one()
        batch_rows = int(pruned.decisions_pruned or 0)
        if batch_rows == 0:
            break
        decisions_pruned += batch_rows
        batches += 1
        if batch_rows < normalized_batch_size:
            break
    return ResolutionDecisionPruneResult(
        candidate_decisions=candidate_decisions,
        decisions_pruned=decisions_pruned,
        batches=batches,
        protected_review_decisions=protected_review_decisions,
        policy_retained_review_decisions=policy_retained_review_decisions,
        dry_run=False,
    )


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

_REVIEW_DECISION_FILTER_SQL = """
    decision.status = 'proposed'
    AND decision.source_kind IN (
        'splink',
        'splink_sample',
        'calibrated_sample',
        'heuristic_sample'
    )
    AND decision.decided_at IS NULL
    AND decision.decision_note IS NULL
    AND (:project_filter_enabled IS FALSE OR decision.project_id = :project_id)
    AND (
        :tenant_filter_enabled IS FALSE
        OR (
            (:tenant_id IS NULL AND decision.tenant_id IS NULL)
            OR decision.tenant_id = :tenant_id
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

_UNRETAINED_REVIEW_DECISION_COUNT_SQL = "\n".join(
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
    review_decisions AS (
        SELECT decision.id, decision.protected, (
    """,
        _POLICY_RETAINS_REVIEW_SQL,
        """
        ) AS retained_by_policy
        FROM entity_resolution_decisions decision
        JOIN active_contracts contract
          ON contract.project_id = decision.project_id
         AND contract.entity_type_name = decision.entity_type_name
         AND (
            (contract.tenant_id IS NULL AND decision.tenant_id IS NULL)
            OR contract.tenant_id = decision.tenant_id
         )
        WHERE
    """,
        _REVIEW_DECISION_FILTER_SQL,
        """
    )
    SELECT
        count(*) FILTER (
            WHERE protected IS FALSE AND retained_by_policy IS FALSE
        )::bigint AS candidate_decisions,
        count(*) FILTER (WHERE protected IS TRUE)::bigint AS protected_review_decisions,
        count(*) FILTER (
            WHERE protected IS FALSE AND retained_by_policy IS TRUE
        )::bigint AS policy_retained_review_decisions
    FROM review_decisions
    """,
    )
)

_UNRETAINED_REVIEW_DECISION_DELETE_SQL = "\n".join(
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
        SELECT decision.id
        FROM entity_resolution_decisions decision
        JOIN active_contracts contract
          ON contract.project_id = decision.project_id
         AND contract.entity_type_name = decision.entity_type_name
         AND (
            (contract.tenant_id IS NULL AND decision.tenant_id IS NULL)
            OR contract.tenant_id = decision.tenant_id
         )
        WHERE
    """,
        _REVIEW_DECISION_FILTER_SQL,
        """
          AND decision.protected IS FALSE
          AND (
    """,
        _POLICY_RETAINS_REVIEW_SQL,
        """
          ) IS FALSE
        ORDER BY decision.id
        LIMIT :batch_size
    ),
    deleted AS (
        DELETE FROM entity_resolution_decisions decision
        USING deletable
        WHERE decision.id = deletable.id
        RETURNING 1
    )
    SELECT count(*)::bigint AS decisions_pruned
    FROM deleted
    """,
    )
)


__all__ = [
    "ResolutionDecisionPruneResult",
    "prune_unretained_review_decisions",
]
