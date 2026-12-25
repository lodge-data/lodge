"""Expansion of parent-revision membership edges affected by new decisions."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import bindparam, text
from sqlmodel import Session

from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
)
from backend.models.knowledge.identity_resolution import EntityGraphRevision
from backend.modules.ontology.identity_resolution.revisions.revision_components import (
    _chunks,
    _ResolutionEdge,
)
from backend.modules.ontology.identity_resolution.revisions.revision_decisions_constants import (
    _COMPONENT_QUERY_CHUNK_SIZE,
)
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)

_CREATE_AFFECTED_ENTITY_TABLE_SQL = """
CREATE TEMP TABLE IF NOT EXISTS tmp_entity_graph_affected_entities (
    entity_id uuid PRIMARY KEY
) ON COMMIT DROP
"""
_TRUNCATE_AFFECTED_ENTITY_TABLE_SQL = "TRUNCATE tmp_entity_graph_affected_entities"
_ANALYZE_AFFECTED_ENTITY_TABLE_SQL = "ANALYZE tmp_entity_graph_affected_entities"
_INSERT_AFFECTED_ENTITY_SQL = """
INSERT INTO tmp_entity_graph_affected_entities (entity_id)
VALUES (:entity_id)
ON CONFLICT DO NOTHING
"""
_CREATE_EFFECTIVE_MEMBERSHIP_TABLE_SQL = """
CREATE TEMP TABLE IF NOT EXISTS tmp_entity_graph_effective_parent_memberships (
    canonical_entity_id uuid NOT NULL,
    member_entity_id uuid PRIMARY KEY,
    source_decision_id uuid
) ON COMMIT DROP
"""
_TRUNCATE_EFFECTIVE_MEMBERSHIP_TABLE_SQL = "TRUNCATE tmp_entity_graph_effective_parent_memberships"
_EFFECTIVE_MEMBERSHIP_INDEX_SQL = """
CREATE INDEX IF NOT EXISTS tmp_entity_graph_effective_parent_memberships_canonical_idx
ON tmp_entity_graph_effective_parent_memberships (canonical_entity_id)
"""
_ANALYZE_EFFECTIVE_MEMBERSHIP_TABLE_SQL = "ANALYZE tmp_entity_graph_effective_parent_memberships"


def mask_retracted_parent_memberships(session: Session, *, revision: EntityGraphRevision) -> None:
    """Write self overrides so retracted parent merges cannot survive in a child."""

    if revision.parent_revision_id is None:
        return
    parent_memberships = effective_revision_membership_cte(
        revision_param="parent_revision_id",
        include_self_overrides=True,
    )
    session.execute(
        text(
            f"""
            WITH RECURSIVE
            {parent_memberships}
            INSERT INTO entity_graph_revision_memberships (
                id, tenant_id, created_at, updated_at, project_id,
                project_branch_id, revision_id, canonical_entity_id,
                member_entity_id, membership_status, source_decision_id, entity_snapshot
            )
            SELECT gen_random_uuid(), :tenant_id, now(), now(), :project_id,
                   :project_branch_id, :revision_id, inherited.member_entity_id,
                   inherited.member_entity_id, 'merged', inherited.source_decision_id,
                   '{{}}'::jsonb
            FROM effective_revision_memberships inherited
            JOIN entity_resolution_decisions decision
              ON decision.id = inherited.source_decision_id
            WHERE decision.status != :accepted_status
            ON CONFLICT ON CONSTRAINT uq_entity_graph_revision_membership_member DO NOTHING
            """
        ),
        {
            "parent_revision_id": revision.parent_revision_id,
            "tenant_id": revision.tenant_id,
            "project_id": revision.project_id,
            "project_branch_id": revision.project_branch_id,
            "revision_id": revision.id,
            "accepted_status": RESOLUTION_DECISION_ACCEPTED,
        },
    )


def _effective_parent_membership_edges(
    session: Session,
    *,
    revision: EntityGraphRevision,
    affected_entity_ids: set[uuid.UUID],
) -> list[_ResolutionEdge]:
    if revision.parent_revision_id is None or not affected_entity_ids:
        return []
    _stage_affected_entity_ids(session, affected_entity_ids=affected_entity_ids)
    _stage_effective_parent_memberships(session, revision=revision)
    if not _parent_revision_has_staged_affected_membership(session, revision=revision):
        return []
    return _expanded_parent_membership_edges(
        session,
        revision=revision,
        affected_entity_ids=affected_entity_ids,
    )


def _parent_revision_has_staged_affected_membership(
    session: Session,
    *,
    revision: EntityGraphRevision,
) -> bool:
    row = session.execute(
        text(
            """
            SELECT 1
            FROM tmp_entity_graph_effective_parent_memberships membership
            JOIN tmp_entity_graph_affected_entities affected
              ON affected.entity_id = membership.member_entity_id
              OR affected.entity_id = membership.canonical_entity_id
            LIMIT 1
            """
        )
    ).first()
    return row is not None


def _expanded_parent_membership_edges(
    session: Session,
    *,
    revision: EntityGraphRevision,
    affected_entity_ids: set[uuid.UUID],
) -> list[_ResolutionEdge]:
    edges: list[_ResolutionEdge] = []
    seen_members: set[uuid.UUID] = set()
    frontier = set(affected_entity_ids)
    stmt = text(
        """
        SELECT
            membership.source_decision_id,
            membership.canonical_entity_id,
            membership.member_entity_id,
            '{}'::jsonb AS entity_snapshot
        FROM tmp_entity_graph_effective_parent_memberships membership
        WHERE (
            membership.member_entity_id IN :entity_ids
            OR membership.canonical_entity_id IN :entity_ids
        )
        """
    ).bindparams(bindparam("entity_ids", expanding=True))
    while frontier:
        rows: list[Any] = []
        for chunk in _chunks(sorted(frontier, key=str), _COMPONENT_QUERY_CHUNK_SIZE):
            rows.extend(
                session.execute(
                    stmt,
                    {
                        "entity_ids": chunk,
                    },
                )
            )
        frontier = set()
        for row in rows:
            if row.member_entity_id in seen_members:
                continue
            seen_members.add(row.member_entity_id)
            edges.append(
                _ResolutionEdge(
                    decision_id=row.source_decision_id,
                    left_entity_id=row.canonical_entity_id,
                    right_entity_id=row.member_entity_id,
                    left_snapshot={},
                    right_snapshot=dict(row.entity_snapshot or {}),
                )
            )
            for entity_id in (row.canonical_entity_id, row.member_entity_id):
                if entity_id not in seen_members:
                    frontier.add(entity_id)
    return edges


def _stage_affected_entity_ids(
    session: Session,
    *,
    affected_entity_ids: set[uuid.UUID],
) -> None:
    session.execute(text(_CREATE_AFFECTED_ENTITY_TABLE_SQL))
    session.execute(text(_TRUNCATE_AFFECTED_ENTITY_TABLE_SQL))
    rows = [{"entity_id": entity_id} for entity_id in sorted(affected_entity_ids, key=str)]
    for chunk in _chunks(rows, _COMPONENT_QUERY_CHUNK_SIZE):
        session.execute(text(_INSERT_AFFECTED_ENTITY_SQL), chunk)
    session.execute(text(_ANALYZE_AFFECTED_ENTITY_TABLE_SQL))


def _stage_effective_parent_memberships(
    session: Session,
    *,
    revision: EntityGraphRevision,
) -> None:
    membership_cte = effective_revision_membership_cte(
        revision_param="parent_revision_id",
        include_self_overrides=True,
    )
    session.execute(text(_CREATE_EFFECTIVE_MEMBERSHIP_TABLE_SQL))
    session.execute(text(_TRUNCATE_EFFECTIVE_MEMBERSHIP_TABLE_SQL))
    session.execute(
        text(
            f"""
            WITH RECURSIVE
            {membership_cte}
            INSERT INTO tmp_entity_graph_effective_parent_memberships (
                canonical_entity_id,
                member_entity_id,
                source_decision_id
            )
            SELECT
                inherited.canonical_entity_id,
                inherited.member_entity_id,
                inherited.source_decision_id
            FROM effective_revision_memberships inherited
            LEFT JOIN entity_resolution_decisions decision
              ON decision.id = inherited.source_decision_id
            -- Retracting a decision has to retract the merge it made. Without
            -- this, a membership rides the parent chain forever: a decision
            -- returned to 'proposed' leaves the query that builds new
            -- revisions, but its merge is inherited by every descendant, so
            -- the retraction changes nothing anyone can see. On the archive corpus
            -- 4,798 sub-floor merges were retracted and still arrived in the
            -- live graph that way.
            --
            -- A NULL source_decision_id is kept: component-union rows have no
            -- decision to re-check, and dropping them would dissolve clusters
            -- nobody retracted.
            WHERE inherited.source_decision_id IS NULL
               OR decision.status = :accepted_status
            """
        ),
        {
            "parent_revision_id": revision.parent_revision_id,
            "accepted_status": RESOLUTION_DECISION_ACCEPTED,
        },
    )
    session.execute(text(_EFFECTIVE_MEMBERSHIP_INDEX_SQL))
    session.execute(text(_ANALYZE_EFFECTIVE_MEMBERSHIP_TABLE_SQL))
