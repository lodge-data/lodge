"""Active graph-component reads used by ontology detail surfaces."""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import same_scope_sql
from backend.modules.ontology.active_revision_access import active_entity_graph_revision_id
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)


def active_component_entity_ids(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    project_branch_id: uuid.UUID | None,
    entity_id: uuid.UUID,
) -> list[uuid.UUID]:
    """Return component identities and their retained Main/branch source records.

    A working copy has a new physical ID, while source contributions and lineage
    remain attached to the original identities. Use the temporal reader's same
    revision-aware source expansion instead of treating the copy as an origin.
    """
    from backend.modules.ontology.timeseries.resolution_sources import source_owners

    component = _active_component_entity_ids(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        project_branch_id=project_branch_id,
        entity_id=entity_id,
    )
    sources = source_owners(
        session,
        entity_ids=component or [entity_id],
        project_id=project_id,
        tenant_id=tenant_id,
    )
    return list(dict.fromkeys([*component, *sources]))


def _active_component_entity_ids(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    project_branch_id: uuid.UUID | None,
    entity_id: uuid.UUID,
) -> list[uuid.UUID]:
    """Keep the canonical-first ordering used by entity profile callers."""

    active_revision_id = active_entity_graph_revision_id(session, project_id=project_id)
    if active_revision_id is None:
        return [entity_id]

    def in_scope(alias: str | None) -> str:
        column = f"{alias}.project_branch_id" if alias else "project_branch_id"
        # Both sides are entity labels: a caller may pass a merged branch's label.
        return same_scope_sql(
            column,
            "CAST(:project_branch_id AS uuid)",
            left_table="entities",
            right_table="entities",
        )

    rows = session.execute(
        text(
            f"""
            WITH RECURSIVE
            {effective_revision_membership_cte(inline=True)},
            scoped_memberships AS NOT MATERIALIZED (
                SELECT membership.*
                FROM effective_revision_memberships membership
                JOIN entities canonical ON canonical.id = membership.canonical_entity_id
                JOIN entities member ON member.id = membership.member_entity_id
                WHERE canonical.tenant_id IS NOT DISTINCT FROM CAST(:tenant_id AS uuid)
                  AND canonical.project_id = :project_id
                  AND {in_scope("canonical")}
                  AND member.tenant_id IS NOT DISTINCT FROM CAST(:tenant_id AS uuid)
                  AND member.project_id = :project_id
                  AND {in_scope("member")}
            ),
            requested AS (
                SELECT id
                FROM entities
                WHERE id = :entity_id
                  AND tenant_id IS NOT DISTINCT FROM CAST(:tenant_id AS uuid)
                  AND project_id = :project_id
                  AND {in_scope(None)}
            ),
            component AS (
                SELECT COALESCE(
                    (
                        SELECT membership.canonical_entity_id
                        FROM scoped_memberships membership
                        WHERE membership.member_entity_id = :entity_id
                        LIMIT 1
                    ),
                    requested.id
                ) AS canonical_entity_id
                FROM requested
            )
            SELECT component.canonical_entity_id AS entity_id, 0 AS rank
            FROM component
            UNION ALL
            SELECT membership.member_entity_id AS entity_id, 1 AS rank
            FROM scoped_memberships membership
            JOIN component
              ON component.canonical_entity_id = membership.canonical_entity_id
            WHERE membership.canonical_entity_id = (SELECT canonical_entity_id FROM component)
            ORDER BY rank, entity_id
            """
        ),
        {
            "active_revision_id": active_revision_id,
            "tenant_id": tenant_id,
            "project_id": project_id,
            "project_branch_id": project_branch_id,
            "entity_id": entity_id,
        },
    ).all()
    return list(dict.fromkeys(row.entity_id for row in rows))


__all__ = ["active_component_entity_ids"]
