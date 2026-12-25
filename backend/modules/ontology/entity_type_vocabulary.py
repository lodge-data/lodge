"""Discover readable type names without counting the project's records."""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import MAIN_MEMBER_BRANCHES_SQL
from backend.modules.ontology.entity_visibility import entity_visibility


def readable_entity_type_names(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    world_only: bool,
) -> list[str]:
    """Seek the next readable type in each disjoint branch owner index.

    DISTINCT and GROUP BY must visit every readable row before returning.
    Each recursive step instead seeks past the previous type and stops at the
    first visible record. The shared visibility builder retains tenant, branch,
    archive, active-resolution and public-embed rules, including unregistered
    types; schema metadata alone cannot say whether a type is readable.
    """

    visibility = entity_visibility(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        world_only=world_only,
    )
    ctes = []
    if visibility.with_clause:
        ctes.append(
            visibility.with_clause.removeprefix("WITH RECURSIVE").removeprefix("WITH").strip()
        )
    source = visibility.table_from_clause or visibility.from_clause
    predicate = visibility.arm_predicates[0] if visibility.arm_predicates else "TRUE"
    query = f"SELECT entity_row.entity_type {source} {visibility.where_clause} AND ({predicate})"
    # Keep the constant owner column in the order too. PostgreSQL otherwise
    # prefers a non-covering tenant/type index and filters other branches.
    order = (
        "entity_row.project_branch_id, entity_row.entity_type"
        if visibility.arm_predicates
        else "entity_row.entity_type"
    )
    ctes.append(f"""readable_type_arm_0(entity_type) AS (
            ({query} ORDER BY {order} LIMIT 1)
            UNION ALL
            SELECT next_type.entity_type FROM readable_type_arm_0 previous_type
            CROSS JOIN LATERAL (
                {query}
                AND entity_row.entity_type > previous_type.entity_type
                ORDER BY {order} LIMIT 1
            ) next_type
        )""")
    result = "SELECT entity_type FROM readable_type_arm_0"
    if visibility.arm_predicates:
        # Like main_owned_key_page, seek each merged owner's index separately.
        # An IN over all members cannot deliver a type-ordered index range.
        member_query = f"SELECT entity_row.entity_type {source} {visibility.where_clause}"
        ctes.append(f"""readable_member_types(owner_id, entity_type) AS (
            SELECT owner.branch_id, first_type.entity_type
            FROM ({MAIN_MEMBER_BRANCHES_SQL}
                  AND main_member.project_id = :project_id) owner
            CROSS JOIN LATERAL (
                {member_query}
                AND entity_row.project_branch_id = owner.branch_id
                ORDER BY {order} LIMIT 1
            ) first_type
            UNION ALL
            SELECT previous_type.owner_id, next_type.entity_type
            FROM readable_member_types previous_type
            CROSS JOIN LATERAL (
                {member_query}
                AND entity_row.project_branch_id = previous_type.owner_id
                AND entity_row.entity_type > previous_type.entity_type
                ORDER BY {order} LIMIT 1
            ) next_type
        )""")
        result += " UNION SELECT entity_type FROM readable_member_types"
    rows = session.execute(
        text("WITH RECURSIVE " + ",\n".join(ctes) + "\n" + result + " ORDER BY entity_type"),
        visibility.params,
    ).scalars()
    return [str(name) for name in rows]
