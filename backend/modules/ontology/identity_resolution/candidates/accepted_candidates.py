"""Accepted candidate filters for graph revision compilation."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.db.row_security_joins import row_security_join
from backend.core.ontology.branch_scope import (
    branch_resource_overlay_predicate_sql,
    branch_scope_sql_params,
)
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_AUTO_MERGE,
    EntityResolutionCandidate,
    EntityResolutionRun,
)
from backend.modules.ontology.active_revision_access import (
    active_entity_graph_revision_id,
)
from backend.modules.ontology.identity_resolution.decisions.branch_visibility import (
    settled_decision_branch_sql,
)
from backend.modules.ontology.identity_resolution.outcomes import SAME_ENTITY
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)

_CREATE_ENDPOINT_TABLE_SQL = """
CREATE TEMP TABLE IF NOT EXISTS tmp_graph_changing_candidate_entities (
    entity_id uuid PRIMARY KEY
) ON COMMIT DROP
"""
_INSERT_ENDPOINT_SQL = """
INSERT INTO tmp_graph_changing_candidate_entities (entity_id)
VALUES (:entity_id)
ON CONFLICT DO NOTHING
"""
_ENDPOINT_INSERT_BATCH_SIZE = 5_000
ACCEPTED_DECISION_RECONCILIATION_SOURCE = "accepted_decision_reconciliation"


def _unapplied_accepted_merge_from_sql() -> str:
    """Built per call, never at import.

    The branch predicates read the ambient scope when the string is BUILT.
    As a module-level f-string this froze at import -- with no branch pinned
    -- so the read was permanently Main-only whatever scope the caller was in.
    """

    winner_join = row_security_join(
        "entities", "winner", "decision.winner_entity_id, decision.source_entity_id"
    )
    retired_join = row_security_join(
        "entities", "retired", "decision.retired_entity_id, decision.candidate_entity_id"
    )
    return f"""
FROM entity_resolution_decisions decision
{winner_join}
 AND winner.project_id = decision.project_id
 AND winner.tenant_id IS NOT DISTINCT FROM decision.tenant_id
 AND winner.archived_at IS NULL
 AND {branch_resource_overlay_predicate_sql("winner", resource_kind="entity")}
{retired_join}
 AND retired.project_id = decision.project_id
 AND retired.tenant_id IS NOT DISTINCT FROM decision.tenant_id
 AND retired.archived_at IS NULL
 AND {branch_resource_overlay_predicate_sql("retired", resource_kind="entity")}
WHERE decision.project_id = :project_id
  AND decision.tenant_id IS NOT DISTINCT FROM :tenant_id
  -- Overlay, matching the entity joins above: the accepted merges Main has
  -- already made are part of this branch's history, so compiling a revision
  -- here has to see them or the branch rebuilds a graph Main already had.
  AND {settled_decision_branch_sql("decision")}
  AND decision.status = 'accepted'
  AND COALESCE(
        decision.resolved_outcome,
        decision.predicted_outcome,
        :same_entity
      ) = :same_entity
  AND (
        :entity_type_name = '*'
        OR decision.entity_type_name = :entity_type_name
        OR decision.entity_type_name = '*'
      )
"""


@dataclass(frozen=True)
class AcceptedMergeApplicationPlan:
    graph_changing_candidates: list[EntityResolutionCandidate]
    reconciliation_decision_ids: list[uuid.UUID]
    reconciliation_count: int
    revision_application_decisions: int


def unapplied_accepted_auto_merge_candidates(
    session: Session,
    *,
    run: EntityResolutionRun,
) -> list[EntityResolutionCandidate]:
    """Replay accepted merges whose recorded endpoints are both still active.

    An accepted decision is authoritative. It must not depend on ANN recall to
    enter a later revision when an earlier activation failed to materialize it.
    """

    rows = _unapplied_accepted_merge_rows(session, run=run, exclude_current_run=True)
    return [
        EntityResolutionCandidate(
            tenant_id=run.tenant_id,
            project_id=run.project_id,
            run_id=run.id,
            contract_id=run.contract_id,
            contract_version=run.contract_version,
            entity_type_name=run.entity_type_name,
            pair_key=str(row.pair_key),
            source_entity_id=row.winner_entity_id,
            candidate_entity_id=row.retired_entity_id,
            source_kind=ACCEPTED_DECISION_RECONCILIATION_SOURCE,
            score=1.0,
            action=RESOLUTION_CANDIDATE_AUTO_MERGE,
            explanation="Reconcile an accepted merge that is not materialized.",
            evidence={"accepted_decision_reconciliation": True},
            decision_id=row.decision_id,
        )
        for row in rows
    ]


def unapplied_accepted_merge_count(
    session: Session,
    *,
    run: EntityResolutionRun,
) -> int:
    count = session.execute(
        text(f"SELECT count(*)::bigint {_unapplied_accepted_merge_from_sql()}"),
        _unapplied_accepted_merge_params(run),
    ).scalar_one()
    return int(count or 0)


def unapplied_accepted_merge_run_ids_and_count(
    session: Session,
    *,
    run: EntityResolutionRun,
) -> tuple[list[uuid.UUID], int, bool]:
    """Return compact source-run ownership for externally reconciled decisions."""

    rows = session.execute(
        text(
            f"""
            SELECT decision.resolution_run_id, count(*)::bigint AS decision_count
            {_unapplied_accepted_merge_from_sql()}
              AND decision.resolution_run_id IS DISTINCT FROM :run_id
            GROUP BY decision.resolution_run_id
            """
        ),
        _unapplied_accepted_merge_params(run),
    ).all()
    run_ids = [row.resolution_run_id for row in rows if row.resolution_run_id is not None]
    return (
        run_ids,
        sum(int(row.decision_count or 0) for row in rows),
        all(row.resolution_run_id is not None for row in rows),
    )


def _unapplied_accepted_merge_rows(
    session: Session,
    *,
    run: EntityResolutionRun,
    exclude_current_run: bool,
) -> list[Any]:
    current_run_clause = (
        "AND decision.resolution_run_id IS DISTINCT FROM :run_id" if exclude_current_run else ""
    )
    return list(
        session.execute(
            text(
                f"""
            SELECT
                decision.id AS decision_id,
                decision.pair_key,
                COALESCE(decision.winner_entity_id, decision.source_entity_id)
                    AS winner_entity_id,
                COALESCE(decision.retired_entity_id, decision.candidate_entity_id)
                    AS retired_entity_id
            {_unapplied_accepted_merge_from_sql()}
              {current_run_clause}
            ORDER BY decision.created_at, decision.id
                """
            ),
            _unapplied_accepted_merge_params(run),
        )
    )


def _unapplied_accepted_merge_params(run: EntityResolutionRun) -> dict[str, Any]:
    return {
        "project_id": run.project_id,
        "tenant_id": run.tenant_id,
        "entity_type_name": run.entity_type_name,
        "run_id": run.id,
        "same_entity": SAME_ENTITY,
        **branch_scope_sql_params(),
    }


def accepted_auto_merge_candidates(
    session: Session,
    *,
    run: EntityResolutionRun,
    candidates: list[EntityResolutionCandidate],
    enabled: bool,
) -> list[EntityResolutionCandidate]:
    if not enabled:
        return []
    decision_ids = {
        candidate.decision_id
        for candidate in candidates
        if candidate.action == RESOLUTION_CANDIDATE_AUTO_MERGE and candidate.decision_id
    }
    if not decision_ids:
        return []
    accepted_ids = set(
        session.exec(
            select(EntityResolutionDecision.id)
            .where(col(EntityResolutionDecision.project_id) == run.project_id)
            .where(col(EntityResolutionDecision.entity_type_name) == run.entity_type_name)
            .where(col(EntityResolutionDecision.id).in_(decision_ids))
            .where(col(EntityResolutionDecision.status) == RESOLUTION_DECISION_ACCEPTED)
        ).all()
    )
    return [
        candidate
        for candidate in candidates
        if candidate.decision_id is not None and candidate.decision_id in accepted_ids
    ]


def graph_changing_auto_merge_candidates(
    session: Session,
    *,
    run: EntityResolutionRun,
    candidates: list[EntityResolutionCandidate],
) -> list[EntityResolutionCandidate]:
    """Return the minimal accepted edges that change the active graph.

    Accepted decisions remain durable audit records. This filter only prevents
    already-connected or transitively redundant edges from compiling another
    identical graph revision and keeping a fixpoint cycle alive.
    """

    active_revision_id = active_entity_graph_revision_id(session, project_id=run.project_id)
    eligible = [
        candidate
        for candidate in candidates
        if candidate.decision_id is not None
        and candidate.source_entity_id is not None
        and candidate.candidate_entity_id is not None
    ]
    if not eligible:
        return []

    canonical_by_entity_id = _active_canonical_ids(
        session,
        active_revision_id=active_revision_id,
        entity_ids={
            entity_id
            for candidate in eligible
            for entity_id in (candidate.source_entity_id, candidate.candidate_entity_id)
            if entity_id is not None
        },
    )
    parent: dict[uuid.UUID, uuid.UUID] = {}

    def find(entity_id: uuid.UUID) -> uuid.UUID:
        root = parent.setdefault(entity_id, entity_id)
        while root != parent[root]:
            parent[root] = parent[parent[root]]
            root = parent[root]
        parent[entity_id] = root
        return root

    def union(left_id: uuid.UUID, right_id: uuid.UUID) -> bool:
        left_root = find(left_id)
        right_root = find(right_id)
        if left_root == right_root:
            return False
        parent[right_root] = left_root
        return True

    # Membership rows are component edges, not a safe one-hop canonical map:
    # sparse revision ancestry can contain a newer reverse override while an
    # older row still exists. Unioning every observed edge handles that history
    # without allowing an already-connected pair to oscillate canonical owner.
    for member_id, canonical_id in canonical_by_entity_id.items():
        union(member_id, canonical_id)

    changing: list[EntityResolutionCandidate] = []
    seen_decisions: set[uuid.UUID] = set()
    for candidate in eligible:
        decision_id = candidate.decision_id
        source_entity_id = candidate.source_entity_id
        candidate_entity_id = candidate.candidate_entity_id
        assert decision_id is not None
        assert source_entity_id is not None
        assert candidate_entity_id is not None
        if decision_id in seen_decisions:
            continue
        seen_decisions.add(decision_id)
        if not union(source_entity_id, candidate_entity_id):
            continue
        changing.append(candidate)
    return changing


def accepted_merge_application_plan(
    session: Session,
    *,
    run: EntityResolutionRun,
    candidates: list[EntityResolutionCandidate],
    enabled: bool,
) -> AcceptedMergeApplicationPlan:
    accepted_candidates = accepted_auto_merge_candidates(
        session,
        run=run,
        candidates=candidates,
        enabled=enabled,
    )
    reconciliation_candidates = (
        unapplied_accepted_auto_merge_candidates(session, run=run) if enabled else []
    )
    accepted_by_decision_id = {
        candidate.decision_id: candidate
        for candidate in [*accepted_candidates, *reconciliation_candidates]
        if candidate.decision_id is not None
    }
    graph_changing_candidates = graph_changing_auto_merge_candidates(
        session,
        run=run,
        candidates=list(accepted_by_decision_id.values()),
    )
    revision_application_decisions = len(
        {
            candidate.decision_id
            for candidate in [*graph_changing_candidates, *reconciliation_candidates]
            if candidate.decision_id is not None
        }
    )
    return AcceptedMergeApplicationPlan(
        graph_changing_candidates=graph_changing_candidates,
        reconciliation_decision_ids=[
            candidate.decision_id
            for candidate in reconciliation_candidates
            if candidate.decision_id is not None
        ],
        reconciliation_count=len(reconciliation_candidates),
        revision_application_decisions=revision_application_decisions,
    )


def _active_canonical_ids(
    session: Session,
    *,
    active_revision_id: uuid.UUID | None,
    entity_ids: set[uuid.UUID],
) -> dict[uuid.UUID, uuid.UUID]:
    if active_revision_id is None or not entity_ids:
        return {}
    session.execute(text(_CREATE_ENDPOINT_TABLE_SQL))
    session.execute(text("TRUNCATE tmp_graph_changing_candidate_entities"))
    rows = [{"entity_id": entity_id} for entity_id in sorted(entity_ids, key=str)]
    for offset in range(0, len(rows), _ENDPOINT_INSERT_BATCH_SIZE):
        session.execute(
            text(_INSERT_ENDPOINT_SQL),
            rows[offset : offset + _ENDPOINT_INSERT_BATCH_SIZE],
        )
    membership_cte = effective_revision_membership_cte(
        member_entity_filter_sql=(
            "EXISTS (SELECT 1 FROM tmp_graph_changing_candidate_entities endpoint "
            "WHERE endpoint.entity_id = membership.member_entity_id)"
        )
    )
    memberships = session.execute(
        text(
            f"""
            WITH RECURSIVE
            {membership_cte}
            SELECT member_entity_id, canonical_entity_id
            FROM effective_revision_memberships
            """
        ),
        {"active_revision_id": active_revision_id},
    )
    return {row.member_entity_id: row.canonical_entity_id for row in memberships}


__all__ = [
    "ACCEPTED_DECISION_RECONCILIATION_SOURCE",
    "AcceptedMergeApplicationPlan",
    "accepted_merge_application_plan",
    "accepted_auto_merge_candidates",
    "graph_changing_auto_merge_candidates",
    "unapplied_accepted_auto_merge_candidates",
    "unapplied_accepted_merge_count",
    "unapplied_accepted_merge_run_ids_and_count",
]
