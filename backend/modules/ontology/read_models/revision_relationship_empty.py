"""Shared requested identities and a conservative empty-relationship proof."""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)
from backend.modules.ontology.read_models.branch_entity_identity import (
    canonical_branch_entity_sql,
    effective_membership_map_cte,
)
from backend.modules.ontology.read_models.foreign_endpoints_sql import ENDPOINT_PROJECT_COLUMNS
from backend.modules.ontology.read_models.revision_relationship_candidates import (
    ENTITY_MEMBERS_RELATION,
)


def requested_relationship_identity_ctes(*, walk: bool) -> str:
    """Resolve the same canonical identities and member set for both reads."""
    identity_joins, graph_id, visible_id = canonical_branch_entity_sql(
        "requested.requested_id", "requested_identity"
    )
    return f"""
            {effective_revision_membership_cte(include_self_overrides=True, inline=not walk)},
            {f"{effective_membership_map_cte()}," if walk else ""}
            requested AS (
                SELECT unnest(CAST(:entity_ids AS uuid[])) AS requested_id
            ),
            requested_canonical AS (
                SELECT requested.requested_id,
                       {graph_id} AS graph_entity_id,
                       {visible_id} AS canonical_entity_id
                FROM requested
                {identity_joins}
            ),
            graph_members AS (
                SELECT requested_id, canonical_entity_id AS entity_id FROM requested_canonical
                UNION
                SELECT requested_id, graph_entity_id AS entity_id FROM requested_canonical
                UNION
                SELECT rc.requested_id, membership.member_entity_id
                FROM requested_canonical rc
                JOIN LATERAL (
                    SELECT member_entity_id FROM effective_revision_memberships
                    WHERE canonical_entity_id IN (rc.graph_entity_id, rc.canonical_entity_id)
                    OFFSET 0
                ) membership ON TRUE
            ),
            {ENTITY_MEMBERS_RELATION} AS (
                SELECT requested_id, entity_id FROM graph_members
                UNION
                SELECT member.requested_id, copy.resource_id
                FROM graph_members member
                JOIN LATERAL (
                  SELECT resource_id FROM project_branch_changes copy
                  WHERE copy.logical_resource_id = member.entity_id
                  AND copy.branch_id = :current_project_branch_id
                  AND copy.project_id = :project_id
                  AND copy.tenant_id IS NOT DISTINCT FROM CAST(:tenant_id AS uuid)
                  AND copy.resource_kind = 'entity'
                  OFFSET 0
                ) copy ON TRUE
                UNION
                SELECT member.requested_id, original.logical_resource_id
                FROM graph_members member
                JOIN LATERAL (
                  SELECT logical_resource_id FROM project_branch_changes original
                  WHERE original.resource_id = member.entity_id
                  AND original.branch_id = :current_project_branch_id
                  AND original.project_id = :project_id
                  AND original.tenant_id IS NOT DISTINCT FROM CAST(:tenant_id AS uuid)
                  AND original.resource_kind = 'entity'
                  OFFSET 0
                ) original ON TRUE
            )
    """


def _no_edge_exists_sql(endpoint: str, owner_column: str) -> str:
    return f"""NOT EXISTS (
                    SELECT 1 FROM entity_members member
                    JOIN entity_relationships relationship
                      ON relationship.{endpoint} = member.entity_id
                    WHERE relationship.{owner_column} = :project_id
                      AND (relationship.tenant_id IS NULL OR relationship.tenant_id = :tenant_id)
                )"""


#: An edge of this project at either endpoint, or another project's edge into a
#: member (its stamp for that side names this project). Separate probes keep
#: each one a point lookup on its own index, and checking across the batch lets
#: PostgreSQL stop on the first matching edge instead of probing every entity.
_NO_CANDIDATE_EDGES = "\n                  AND ".join(
    _no_edge_exists_sql(endpoint, owner_column)
    for endpoint, stamp in ENDPOINT_PROJECT_COLUMNS.items()
    for owner_column in ("project_id", stamp)
)


def relationship_windows_proven_empty(
    session: Session, *, identity_ctes: str, params: dict[str, object]
) -> dict[uuid.UUID, uuid.UUID] | None:
    """Return canonical IDs only when no candidate of either storage shape exists.

    Probe all physical edges, without narrowing status, time, branch, or policy,
    including other projects' edges into the requested entities.
    Any bundled observation anywhere in the project also prevents the proof.
    A positive or uncertain result always uses the complete governed query.
    The shared identity CTE includes merged members and branch working copies.
    """
    rows = (
        session.execute(
            text(f"""
            WITH RECURSIVE {identity_ctes}
            SELECT rc.requested_id, rc.canonical_entity_id
            FROM requested_canonical rc
            WHERE NOT EXISTS (
                SELECT 1 FROM tabular_relationship_bundles bundle
                WHERE bundle.project_id = :project_id
                  AND (bundle.tenant_id IS NULL OR bundle.tenant_id = :tenant_id)
            )
              AND {_NO_CANDIDATE_EDGES}
            ORDER BY rc.requested_id
        """),
            params,
        )
        .mappings()
        .all()
    )
    if not rows:
        return None
    return {row["requested_id"]: row["canonical_entity_id"] for row in rows}
