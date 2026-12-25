"""Integrity counts for relationships whose endpoints belong to another project.

An edge between two projects of one tenant is legal. Its foreign endpoint is
audited against its owner, on the owner's Main, and an edge is reported when
that endpoint ended without a successor:

* ``foreign_tombstoned_target_edges``: the owner deleted the entity and left a
  tombstone saying why (the link shows as a link to a deleted record);
* ``foreign_missing_target_edges``: the owner has neither the entity nor a
  tombstone for it;
* ``foreign_archived_target_edges``: the owner archived the entity without
  merging it into another and without a tombstone.

An endpoint the owner merged into another entity is not a finding: reads follow
the owner's membership to the survivor. An endpoint in a different tenant is
never legal and is added to ``cross_scope_endpoint_edges``.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import (
    branch_resource_overlay_predicate_sql,
    branch_scope_sql_params,
    selected_branch_scope,
)
from backend.core.ontology.branch_visibility import main_owned_sql
from backend.models.projects.projects import Project
from backend.modules.ontology.active_revision_access import active_entity_graph_revision_ids
from backend.modules.ontology.relationship_integrity_staging import exact_tenant_predicate

FOREIGN_LINK_COUNT_KEYS: tuple[str, ...] = (
    "foreign_link_edges",
    "foreign_tombstoned_target_edges",
    "foreign_missing_target_edges",
    "foreign_archived_target_edges",
)


#: Each relationship ``r`` once per endpoint, as ``endpoint(entity_id, owner_project_id)``.
#: ``owner_project_id`` is NULL for an endpoint of the relationship's own project.
RELATIONSHIP_ENDPOINTS_SQL = """
        CROSS JOIN LATERAL (
            VALUES (r.from_entity_id, r.from_entity_project_id),
                   (r.to_entity_id, r.to_entity_project_id)
        ) AS endpoint(entity_id, owner_project_id)"""


def owner_main_revisions(
    session: Session, owner_project_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """Each owner project's active revision on its Main, whatever branch is selected."""

    owners = tuple(sorted(set(owner_project_ids), key=str))
    with selected_branch_scope(None):
        return active_entity_graph_revision_ids(session, project_ids=owners)


def _foreign_endpoints_sql(project: Project) -> str:
    return f"""
        SELECT r.id, r.tenant_id, endpoint.entity_id, endpoint.owner_project_id
        FROM entity_relationships r{RELATIONSHIP_ENDPOINTS_SQL}
        WHERE r.project_id = :project_id
          AND {exact_tenant_predicate("r", project)}
          AND (r.from_entity_project_id IS NOT NULL OR r.to_entity_project_id IS NOT NULL)
          AND endpoint.owner_project_id IS NOT NULL
          AND {branch_resource_overlay_predicate_sql("r", resource_kind="relationship")}
          AND r.review_status = 'accepted'"""


def _owner_revisions(
    session: Session, project: Project, params: dict[str, Any]
) -> dict[uuid.UUID, uuid.UUID]:
    """Each owner project's active revision on its Main, whatever branch is selected."""

    owners = session.execute(
        text(f"SELECT DISTINCT owner_project_id FROM ({_foreign_endpoints_sql(project)}) fe"),
        params,
    ).scalars()
    return owner_main_revisions(session, owners)


def foreign_link_counts(session: Session, project: Project) -> dict[str, int]:
    """Counts of the project's cross-project edges by the state of their foreign endpoint."""

    params = {"project_id": project.id, "tenant_id": project.tenant_id, **branch_scope_sql_params()}
    revisions = _owner_revisions(session, project, params)
    row = (
        session.execute(
            text(
                f"""
                WITH foreign_endpoints AS ({_foreign_endpoints_sql(project)}
                ), owner_revision AS (
                    SELECT * FROM unnest(
                        CAST(:owner_project_ids AS uuid[]), CAST(:revision_ids AS uuid[])
                    ) AS given(project_id, revision_id)
                ), judged AS (
                    SELECT fe.id,
                           fe.tenant_id IS DISTINCT FROM owner_entity.tenant_id
                               AND owner_entity.id IS NOT NULL AS other_tenant,
                           owner_entity.id IS NULL AS gone,
                           owner_entity.archived_at IS NOT NULL AS archived,
                           gone_marker.entity_id IS NOT NULL AS tombstoned,
                           redirect.member_entity_id IS NOT NULL AS merged
                    FROM foreign_endpoints fe
                    LEFT JOIN entities owner_entity
                      ON owner_entity.id = fe.entity_id
                     AND owner_entity.project_id = fe.owner_project_id
                     AND {main_owned_sql("owner_entity", table="entities")}
                    LEFT JOIN entity_tombstones gone_marker
                      ON gone_marker.entity_id = fe.entity_id
                    LEFT JOIN owner_revision ON owner_revision.project_id = fe.owner_project_id
                    LEFT JOIN entity_graph_effective_memberships redirect
                      ON redirect.revision_id = owner_revision.revision_id
                     AND redirect.member_entity_id = fe.entity_id
                     AND redirect.canonical_entity_id <> redirect.member_entity_id
                )
                SELECT
                    (SELECT count(DISTINCT id) FROM foreign_endpoints)::bigint
                        AS foreign_link_edges,
                    count(DISTINCT id) FILTER (WHERE other_tenant)::bigint AS other_tenant_edges,
                    count(DISTINCT id) FILTER (
                        WHERE tombstoned AND (gone OR archived)
                    )::bigint AS foreign_tombstoned_target_edges,
                    count(DISTINCT id) FILTER (
                        WHERE gone AND NOT tombstoned
                    )::bigint AS foreign_missing_target_edges,
                    count(DISTINCT id) FILTER (
                        WHERE archived AND NOT tombstoned AND NOT merged
                    )::bigint AS foreign_archived_target_edges
                FROM judged
                """
            ),
            {
                **params,
                "owner_project_ids": list(revisions),
                "revision_ids": list(revisions.values()),
            },
        )
        .mappings()
        .one()
    )
    return {key: int(value or 0) for key, value in dict(row).items()}


def with_foreign_link_counts(base: Any, session: Session, project: Project) -> dict[str, Any]:
    """The audit row with the foreign counts added and cross-tenant edges counted as cross scope."""

    counts = foreign_link_counts(session, project)
    row = dict(base)
    row["cross_scope_endpoint_edges"] = int(row.get("cross_scope_endpoint_edges") or 0) + (
        counts.pop("other_tenant_edges")
    )
    row.update(counts)
    return row


__all__ = [
    "FOREIGN_LINK_COUNT_KEYS",
    "RELATIONSHIP_ENDPOINTS_SQL",
    "foreign_link_counts",
    "owner_main_revisions",
    "with_foreign_link_counts",
]
