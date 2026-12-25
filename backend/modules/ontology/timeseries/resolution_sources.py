"""Read source history through the selected graph revision without moving it."""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable
from functools import cache

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import (
    branch_resource_overlay_predicate_sql,
    branch_scope_sql_params,
)
from backend.core.ontology.branch_visibility import branch_owned_sql, main_owned_sql
from backend.models.knowledge.entities import Entity
from backend.modules.ontology.active_revision_access import active_entity_graph_revision_ids
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)
from backend.modules.ontology.read_models.branch_entity_identity import canonical_branch_entity_sql


def source_owners(
    session: Session,
    *,
    entity_ids: Iterable[uuid.UUID],
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None = None,
) -> dict[uuid.UUID, set[uuid.UUID]]:
    """Map each source entity to requested entities whose histories include it.

    Source IDs and reference IDs stay intact for cache lookup, attribution and
    revision rollback. Membership is read afresh so activating a different
    revision changes the answer without rewriting millions of observations.
    """
    ids = list(dict.fromkeys(entity_ids))
    owners = {entity_id: {entity_id} for entity_id in ids}
    if not ids:
        return owners
    if project_id is None:
        statement = select(Entity.id, Entity.project_id).where(
            col(Entity.id).in_(ids), col(Entity.tenant_id).is_not_distinct_from(tenant_id)
        )
        projects: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
        for entity_id, scoped_project in session.exec(statement).all():
            projects[scoped_project].append(entity_id)
    else:
        projects = {project_id: ids}
    revisions = active_entity_graph_revision_ids(session, project_ids=tuple(projects))
    for scoped_project, scoped_ids in projects.items():
        revision_id = revisions.get(scoped_project)
        rows = session.execute(
            text(_source_owner_query()),
            {
                "active_revision_id": revision_id,
                "entity_ids": scoped_ids,
                "project_id": scoped_project,
                "tenant_id": tenant_id,
                **branch_scope_sql_params(),
            },
        ).all()
        for source_id, canonical_id in rows:
            owners.setdefault(source_id, set()).add(canonical_id)
    return owners


@cache
def _source_owner_query() -> str:
    identity_joins, graph_id, visible_id = canonical_branch_entity_sql(
        "requested.requested_id", "history_identity"
    )

    def query(membership_cte: str) -> str:
        return f"""
                WITH RECURSIVE
                {membership_cte},
                requested AS (
                    SELECT unnest(CAST(:entity_ids AS uuid[])) AS requested_id
                ),
                identities AS (
                    SELECT requested.requested_id, {graph_id} AS graph_id,
                           {visible_id} AS visible_id
                    FROM requested
                    {identity_joins}
                ),
                members AS (
                    SELECT requested_id, visible_id, graph_id AS source_id FROM identities
                    UNION
                    SELECT requested_id, visible_id, visible_id FROM identities
                    UNION
                    SELECT requested_id, visible_id, membership.member_entity_id
                    FROM identities
                    JOIN LATERAL (
                        SELECT member_entity_id FROM effective_revision_memberships
                        WHERE canonical_entity_id IN (identities.graph_id, identities.visible_id)
                        OFFSET 0
                    ) membership ON TRUE
                ),
                sources AS (
                    SELECT * FROM members
                    UNION
                    SELECT member.requested_id, member.visible_id, copy.resource_id
                    FROM members member
                    JOIN LATERAL (
                        SELECT resource_id FROM project_branch_changes copy
                        WHERE copy.logical_resource_id = member.source_id
                          AND copy.branch_id = :current_project_branch_id
                          AND copy.project_id = :project_id
                          AND copy.tenant_id IS NOT DISTINCT FROM CAST(:tenant_id AS uuid)
                          AND copy.resource_kind = 'entity'
                        OFFSET 0
                    ) copy ON TRUE
                )
                SELECT sources.source_id, sources.requested_id
                FROM sources
                JOIN entities source ON source.id = sources.source_id
                JOIN entities canonical ON canonical.id = sources.visible_id
                WHERE source.project_id = :project_id
                  AND canonical.project_id = :project_id
                  AND source.tenant_id IS NOT DISTINCT FROM :tenant_id
                  AND canonical.tenant_id IS NOT DISTINCT FROM :tenant_id
                  AND ({main_owned_sql("source", table="entities")}
                       OR {
            branch_owned_sql("source", param="current_project_branch_id", table="entities")
        })
                  AND canonical.archived_at IS NULL
                  -- The merge fold rule: a member's history reaches the
                  -- canonical only without a record requirement of its own
                  -- or under exactly the canonical's.
                  AND (source.access_tuple_id IS NULL
                       OR source.access_tuple_id IS NOT DISTINCT FROM canonical.access_tuple_id)
                  AND {branch_resource_overlay_predicate_sql("canonical", resource_kind="entity")}
            """

    persisted = query("""
        effective_revision_memberships AS NOT MATERIALIZED (
            SELECT canonical_entity_id, member_entity_id, membership_status, source_decision_id
            FROM entity_graph_effective_memberships
            WHERE revision_id = :active_revision_id
        )
    """)
    historical = query(effective_revision_membership_cte(include_self_overrides=True, inline=True))
    available = """EXISTS (
        SELECT 1 FROM entity_graph_effective_membership_completions
        WHERE revision_id = :active_revision_id
    )"""
    # Separate plans prevent the recursive fallback's cardinality estimates from
    # turning bounded persisted lookups into repeated project-wide scans. Keep
    # both guards in this statement: activation can prune the old persisted rows
    # between statements, so a Python-side presence check would lose history.
    return f"""
        SELECT * FROM ({persisted}) persisted_sources WHERE {available}
        UNION ALL
        SELECT * FROM ({historical}) historical_sources WHERE NOT {available}
    """
