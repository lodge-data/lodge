"""Set-based graph revision membership writes for disjoint accepted pairs."""

from __future__ import annotations

import uuid

from sqlalchemy import bindparam, text
from sqlmodel import Session

from backend.models.knowledge.entity_resolution_decisions import RESOLUTION_DECISION_ACCEPTED
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_AUTO_MERGE,
    EntityGraphRevision,
    EntityResolutionCandidate,
)
from backend.modules.ontology.identity_resolution.revisions.revision_effective_store import (
    invalidate_effective_memberships,
)
from backend.modules.ontology.identity_resolution.revisions.revision_fast_pair_checks import (
    revision_has_no_parent_or_table_memberships,
    revision_has_table_memberships,
)
from backend.modules.ontology.identity_resolution.revisions.revision_fast_pairs_sql import (
    _ANALYZE_PAIR_INPUT_TABLE_SQL,
    _CREATE_PAIR_INPUT_TABLE_SQL,
    _DECISION_PAIR_INPUT_STATS_SQL,
    _HAS_CROSS_TYPE_PAIR_SQL,
    _INDEX_PAIR_INPUT_TABLE_SQL,
    _INSERT_DECISION_PAIR_INPUT_SQL,
    _INSERT_DECISION_PAIR_MEMBERSHIPS_SQL,
    _INSERT_PAIR_INPUT_SQL,
    _INSERT_PAIR_MEMBERSHIPS_SQL,
    _PAIR_ENTITY_TYPES_SQL,
    _TRUNCATE_PAIR_INPUT_TABLE_SQL,
)
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)
from backend.modules.ontology.identity_resolution.revisions.survivor_ranking import (
    compatible_required_types,
    sql_json_param,
)
from backend.modules.ontology.identity_resolution.type_scope import type_ranking_inputs


def apply_disjoint_pair_memberships_if_possible(
    session: Session,
    *,
    revision: EntityGraphRevision,
    candidates: list[EntityResolutionCandidate] | None,
    timestamp: object,
) -> bool:
    if candidates is None:
        return False
    pair_rows = _candidate_pair_rows(candidates)
    if not pair_rows:
        return False
    affected_entity_ids = [
        entity_id
        for row in pair_rows
        for entity_id in (row["left_entity_id"], row["right_entity_id"])
    ]
    if len(set(affected_entity_ids)) != len(affected_entity_ids):
        return False

    params = {
        "tenant_id": revision.tenant_id,
        "project_id": revision.project_id,
        "project_branch_id": revision.project_branch_id,
        "revision_id": revision.id,
        "timestamp": timestamp,
        "expected_pair_count": len(pair_rows),
    }
    session.execute(text(_CREATE_PAIR_INPUT_TABLE_SQL))
    session.execute(text(_TRUNCATE_PAIR_INPUT_TABLE_SQL))
    session.execute(text(_INSERT_PAIR_INPUT_SQL), pair_rows)
    _ensure_pair_input_indexes(session)
    session.execute(text(_ANALYZE_PAIR_INPUT_TABLE_SQL))
    if _parent_revision_has_affected_membership(session, revision=revision):
        return False
    if revision_has_table_memberships(session, revision_id=revision.id):
        return False
    invalidate_effective_memberships(session, revision_ids=[revision.id])
    row = session.execute(
        text(_INSERT_PAIR_MEMBERSHIPS_SQL),
        {**params, **_ranking_params(session, revision=revision)},
    ).one()
    return int(row.inserted_count or 0) == len(pair_rows)


def _ranking_params(session: Session, *, revision: EntityGraphRevision) -> dict[str, object]:
    """Inputs the SQL ranking needs that only the Python type DAG can answer.

    Type depth and the type each requirement is compatible with come from the
    same functions the component path calls, so the two paths rank alike.
    """

    entity_types = {str(row.entity_type) for row in session.execute(text(_PAIR_ENTITY_TYPES_SQL))}
    parent_by_type, depths = type_ranking_inputs(
        session,
        tenant_id=revision.tenant_id,
        project_id=revision.project_id,
        entity_types=entity_types,
    )
    return {
        "type_depths": sql_json_param(depths),
        "compatible_types": sql_json_param(
            compatible_required_types(entity_types, parent_by_type=parent_by_type)
        ),
    }


def apply_decision_pair_memberships_if_possible(
    session: Session,
    *,
    revision: EntityGraphRevision,
    source_run_ids: list[uuid.UUID],
    timestamp: object,
) -> bool:
    if not source_run_ids:
        return False
    params = {
        "tenant_id": revision.tenant_id,
        "project_id": revision.project_id,
        "project_branch_id": revision.project_branch_id,
        "revision_id": revision.id,
        "timestamp": timestamp,
        "accepted_status": RESOLUTION_DECISION_ACCEPTED,
        "source_run_ids": source_run_ids,
    }
    session.execute(text(_CREATE_PAIR_INPUT_TABLE_SQL))
    session.execute(text(_TRUNCATE_PAIR_INPUT_TABLE_SQL))
    session.execute(
        text(_INSERT_DECISION_PAIR_INPUT_SQL).bindparams(
            bindparam("source_run_ids", expanding=True)
        ),
        params,
    )
    _ensure_pair_input_indexes(session)
    session.execute(text(_ANALYZE_PAIR_INPUT_TABLE_SQL))
    if bool(session.execute(text(_HAS_CROSS_TYPE_PAIR_SQL)).scalar_one()):
        return False
    stats = session.execute(text(_DECISION_PAIR_INPUT_STATS_SQL)).one()
    pair_count = int(stats.pair_count or 0)
    if pair_count == 0:
        return False
    if bool(stats.has_duplicate_retired_entity):
        return False
    if bool(stats.has_retired_also_winner):
        return False
    if _parent_revision_has_affected_membership(session, revision=revision):
        return False
    if revision_has_table_memberships(session, revision_id=revision.id):
        return False
    invalidate_effective_memberships(session, revision_ids=[revision.id])
    row = session.execute(
        text(_INSERT_DECISION_PAIR_MEMBERSHIPS_SQL),
        {**params, "expected_pair_count": pair_count},
    ).one()
    return int(row.inserted_count or 0) == pair_count


def _candidate_pair_rows(
    candidates: list[EntityResolutionCandidate],
) -> list[dict[str, uuid.UUID]]:
    rows: list[dict[str, uuid.UUID]] = []
    seen_decision_ids: set[uuid.UUID] = set()
    for candidate in candidates:
        if (
            candidate.action != RESOLUTION_CANDIDATE_AUTO_MERGE
            or candidate.decision_id is None
            or candidate.source_entity_id is None
            or candidate.candidate_entity_id is None
            or candidate.decision_id in seen_decision_ids
        ):
            continue
        seen_decision_ids.add(candidate.decision_id)
        rows.append(
            {
                "decision_id": candidate.decision_id,
                "left_entity_id": candidate.source_entity_id,
                "right_entity_id": candidate.candidate_entity_id,
            }
        )
    return rows


def _ensure_pair_input_indexes(session: Session) -> None:
    for statement in _INDEX_PAIR_INPUT_TABLE_SQL:
        session.execute(text(statement))


def _parent_revision_has_affected_membership(
    session: Session,
    *,
    revision: EntityGraphRevision,
) -> bool:
    if revision.parent_revision_id is None:
        return False
    if revision_has_no_parent_or_table_memberships(
        session,
        revision_id=revision.parent_revision_id,
    ):
        return False
    membership_cte = effective_revision_membership_cte(
        revision_param="parent_revision_id",
        include_self_overrides=True,
    )
    row = session.execute(
        text(
            f"""
            WITH RECURSIVE
            {membership_cte},
            affected_entities AS (
                SELECT left_entity_id AS entity_id
                FROM tmp_entity_graph_disjoint_pair_inputs
                UNION
                SELECT right_entity_id AS entity_id
                FROM tmp_entity_graph_disjoint_pair_inputs
            )
            SELECT 1
            FROM effective_revision_memberships membership
            JOIN affected_entities affected
              ON affected.entity_id = membership.member_entity_id
              OR affected.entity_id = membership.canonical_entity_id
            LIMIT 1
            """
        ),
        {
            "parent_revision_id": revision.parent_revision_id,
        },
    ).first()
    return row is not None
