"""Entity merges as access-rule traversal sees them: the way every graph read does.

A resolution merge archives its members and leaves their relationships where
they were stored; the active entity graph revision answers for each member with
its surviving entity. Traversal therefore reads an entity's edges at the entity
and at every member merged into it, and resolves a stored far endpoint to its
survivor. Dependency invalidation widens the same way, so a change on either
side of a merge reclassifies what reads across it.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.db.row_security_joins import row_security_join
from backend.core.ontology.branch_scope_sql import branch_scope_sql_params
from backend.modules.ontology.active_revision_access import active_entity_graph_revision_id
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)
from backend.modules.ontology.read_models.branch_entity_identity import (
    canonical_branch_entity_sql,
    effective_membership_map_cte,
)
from backend.modules.ontology.read_models.revision_relationship_empty import (
    requested_relationship_identity_ctes,
)

#: The active revision's effective memberships, built once per statement and
#: read per edge through ``effective_membership_map``. Binds ``:active_revision_id``.
MEMBERSHIPS_CTE = (
    f"{effective_revision_membership_cte(include_self_overrides=True)}, "
    f"{effective_membership_map_cte()}"
)
#: ``requested(id, logical_id, near_id)`` bound from :attr:`MergedGraph.params`.
REQUESTED_CTE = (
    "requested AS (SELECT * FROM unnest(CAST(:origins AS uuid[]), "
    "CAST(:logical AS uuid[]), CAST(:near AS uuid[])) requested(id, logical_id, near_id))"
)


@dataclass(frozen=True)
class MergedGraph:
    """For each requested entity, every id its stored edges may name.

    That is the entity, its logical identity, each entity the active revision
    merged into it, and the selected-branch copies of those, computed by the
    graph read model's own identity CTEs.
    """

    near: tuple[tuple[uuid.UUID, uuid.UUID, uuid.UUID], ...]
    scope: dict[str, Any]

    @classmethod
    def read(
        cls, session: Session, project: uuid.UUID, identifiers: Sequence[uuid.UUID]
    ) -> MergedGraph:
        scope = _scope(session, project)
        rows = session.execute(
            text(
                f"WITH RECURSIVE {requested_relationship_identity_ctes(walk=False)}, "
                "origin AS (SELECT origin.id,"
                "coalesce(i.logical_asset_id,origin.id) AS logical_id "
                "FROM entities origin LEFT JOIN lodge_private.asset_access_instances i "
                "ON i.project_id=origin.project_id AND i.asset_kind='entity' "
                "AND i.asset_id=origin.id "
                "WHERE origin.project_id=:project_id AND origin.id=ANY(:entity_ids)) "
                "SELECT origin.id, origin.logical_id, member.entity_id FROM origin "
                f"JOIN entity_members member ON member.requested_id=origin.id "
                "UNION SELECT id, logical_id, logical_id FROM origin"
            ),
            {**scope, "entity_ids": list(identifiers)},
        ).all()
        return cls(tuple(sorted((row[0], row[1], row[2]) for row in rows)), scope)

    @property
    def params(self) -> dict[str, Any]:
        return {
            **self.scope,
            "origins": [row[0] for row in self.near],
            "logical": [row[1] for row in self.near],
            "near": [row[2] for row in self.near],
        }


def far_endpoint_sql(far_sql: str) -> tuple[str, str]:
    """Joins resolving a stored far endpoint to its visible survivor ``e``, and its predicate.

    Needs ``MEMBERSHIPS_CTE``, ``REQUESTED_CTE`` and ``projects p`` joined before.
    An edge that reaches the requested entity only through a merge is internal
    to it, as in every graph read; an edge stored from a record to itself is
    kept.
    """
    identity, far_id, _ = canonical_branch_entity_sql(far_sql, "far_identity", membership_map=True)
    joins = (
        f"{identity} LEFT JOIN project_branch_changes change ON change.project_id=p.id "
        "AND change.branch_id=CAST(:current_project_branch_id AS uuid) "
        f"AND change.resource_kind='entity' AND change.logical_resource_id={far_id} "
        + row_security_join("entities", "e", f"change.resource_id, {far_id}")
        + " AND e.project_id=p.id"
    )
    own = "(requested.id, requested.logical_id)"
    predicate = (
        "e.tenant_id IS NOT DISTINCT FROM p.tenant_id AND e.archived_at IS NULL "
        "AND change.change_type IS DISTINCT FROM 'deleted' "
        f"AND NOT ({far_id} IN {own} AND NOT ({far_sql} IN {own} AND requested.near_id IN {own}))"
    )
    return joins, predicate


def merge_family(
    session: Session, project: uuid.UUID, identifiers: Iterable[uuid.UUID]
) -> set[uuid.UUID]:
    """``identifiers`` with each one's survivor and every member merged into those survivors."""
    ids = list(set(identifiers))
    if not ids:
        return set()
    rows = session.scalars(
        text(
            f"WITH RECURSIVE {effective_revision_membership_cte(include_self_overrides=True)}, "
            "seed AS (SELECT unnest(CAST(:ids AS uuid[])) AS id), "
            "survivor AS (SELECT coalesce(m.canonical_entity_id, seed.id) AS id FROM seed "
            "LEFT JOIN effective_revision_memberships m ON m.member_entity_id=seed.id) "
            "SELECT id FROM survivor UNION SELECT member_entity_id "
            "FROM effective_revision_memberships "
            "WHERE canonical_entity_id = ANY(ARRAY(SELECT id FROM survivor))"
        ),
        {"ids": ids, **_scope(session, project)},
    )
    return set(ids) | set(rows)


def _scope(session: Session, project: uuid.UUID) -> dict[str, Any]:
    return {
        **branch_scope_sql_params(),
        "project_id": project,
        "tenant_id": session.scalar(
            text("SELECT tenant_id FROM projects WHERE id=:p"), {"p": project}
        ),
        "active_revision_id": active_entity_graph_revision_id(session, project_id=project),
    }
