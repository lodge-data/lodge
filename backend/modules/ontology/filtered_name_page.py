"""Small filtered name pages, proven against candidates in one statement."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from dataclasses import replace

from backend.core.ontology.branch_visibility import MAIN_MEMBER_BRANCHES_SQL, branch_owned_sql
from backend.core.ontology.branch_visibility_arms import main_arms_sql
from backend.modules.ontology.entity_order_candidates import MAX_OWNER_ARMS
from backend.modules.ontology.entity_ordering import CursorBoundary, EntityOrder
from backend.modules.ontology.entity_visibility import EntityVisibility
from backend.modules.ontology.entity_visibility_models import EntityPageRow
from backend.modules.ontology.entity_visibility_page import CandidatePageProof, page_for_visibility


def filtered_name_page(
    *,
    order: EntityOrder,
    visibility_for_ids: Callable[[Sequence[uuid.UUID] | None], EntityVisibility],
    cursor_entity_id: uuid.UUID | None,
    limit: int,
    offset: int,
    projected_fields: Sequence[str],
    compact: bool,
    defer_protected_values: bool,
) -> list[EntityPageRow] | None:
    """Return a proven page, or None when the ordinary full query is needed.

    Candidate names, the cursor, every visibility guard and the completeness
    proof share one Postgres statement snapshot. The candidate set is a
    superset; if it is too small to prove the page, the caller runs the full
    query.
    """

    direction = "DESC" if order.direction == "desc" else "ASC"
    bound = "<=" if order.direction == "desc" else ">="
    window = (offset + limit) * 2 + 64
    owner_limit = MAX_OWNER_ARMS - 1
    visibility = visibility_for_ids(None)
    search = "AND canonical_name ILIKE :search_query" if visibility.params["search_query"] else ""
    cursor_params = {}
    if cursor_entity_id is not None:
        cursor = visibility_for_ids([cursor_entity_id])
        cursor_params = cursor.params
        cursor_sql = f"""ordered_page_cursor AS MATERIALIZED (
            {cursor.with_clause}
            SELECT entity_row.canonical_name {cursor.from_clause} {cursor.where_clause}
        )"""
        after = f"AND canonical_name {bound} (SELECT canonical_name FROM ordered_page_cursor)"
        boundary = CursorBoundary(entity_id=cursor_entity_id, sort_value="")
    else:
        cursor_sql = "ordered_page_cursor AS (SELECT NULL::text AS canonical_name WHERE FALSE)"
        after = ""
        boundary = None
    owners = f"""ordered_page_owners AS MATERIALIZED (
        SELECT branch_id FROM (
            {MAIN_MEMBER_BRANCHES_SQL} AND main_member.project_id = :project_id
            UNION SELECT CAST(:current_project_branch_id AS uuid)
            WHERE CAST(:current_project_branch_id AS uuid) IS NOT NULL
        ) owners LIMIT :candidate_owner_limit
    )"""
    main_owner = main_arms_sql(None, table="entities")[0]
    branch_owner = branch_owned_sql(None, owner_alias="owner")
    candidates = f"""ordered_entity_candidates AS MATERIALIZED (
        SELECT id, canonical_name FROM (
          (SELECT id, canonical_name FROM entities
           WHERE project_id = :project_id AND entity_type = :entity_type
             AND archived_at IS NULL AND {main_owner} {search} {after}
           ORDER BY canonical_name {direction}, id LIMIT :candidate_window)
          UNION ALL
          (SELECT item.id, item.canonical_name FROM ordered_page_owners owner
           CROSS JOIN LATERAL (
             SELECT id, canonical_name FROM entities
             WHERE project_id = :project_id AND entity_type = :entity_type
               AND archived_at IS NULL AND {branch_owner} {search} {after}
             ORDER BY canonical_name {direction}, id LIMIT :candidate_window
           ) item)
        ) raw ORDER BY canonical_name {direction}, id LIMIT :candidate_window
    )"""
    prefix = (
        "WITH RECURSIVE\n" if visibility.with_clause.startswith("WITH RECURSIVE\n") else "WITH\n"
    )
    existing = visibility.with_clause[len(prefix) :] if visibility.with_clause else ""
    with_clause = prefix + ",\n".join((cursor_sql, owners, candidates, existing))
    visibility = replace(
        visibility,
        with_clause=with_clause,
        params={
            **visibility.params,
            **cursor_params,
            "candidate_window": window,
            "candidate_owner_limit": owner_limit + 1,
        },
    )
    return page_for_visibility(
        visibility,
        order=order,
        cursor_boundary=boundary,
        limit=limit,
        offset=offset,
        projected_fields=projected_fields,
        compact=compact,
        ordered_candidates=False,
        defer_protected_values=defer_protected_values,
        candidate_proof=CandidatePageProof(window, cursor_entity_id is not None, owner_limit),
    )
