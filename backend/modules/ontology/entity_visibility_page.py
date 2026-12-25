"""Ordered pages and final-row projections over an existing governed visibility."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Sequence

from sqlalchemy import text

from backend.modules.ontology.entity_order_candidates import order_candidates
from backend.modules.ontology.entity_ordering import CursorBoundary, EntityOrder, ordering_sql
from backend.modules.ontology.entity_visibility_models import EntityPageRow
from backend.modules.ontology.read_model_entity_summaries import (
    fast_projected_properties_sql,
    overlay_readable_projected_values,
    projected_properties_by_id,
)

if TYPE_CHECKING:
    from backend.modules.ontology.entity_visibility import EntityVisibility


@dataclass(frozen=True)
class CandidatePageProof:
    """Bounds for candidates and their cursor, computed in the page statement."""

    window: int
    has_cursor: bool
    owner_limit: int


def page_for_visibility(
    visibility: EntityVisibility,
    *,
    order: EntityOrder,
    cursor_entity_id: uuid.UUID | None = None,
    cursor_boundary: CursorBoundary | None = None,
    limit: int,
    offset: int = 0,
    include_total: bool = False,
    projected_fields: Sequence[str] = (),
    compact: bool = False,
    ordered_candidates: bool = True,
    defer_protected_values: bool = False,
    candidate_proof: CandidatePageProof | None = None,
) -> list[EntityPageRow] | None:
    """One ordered page; cursor boundaries resolve under these same guards.

    ``cursor_boundary`` must come from this visibility, never a client.
    ``ordered_candidates`` reads sorted sidecar candidates; callers with
    a subset that cannot prove its requested order must disable it.
    """

    boundary = cursor_boundary
    if cursor_entity_id is not None:
        boundary = visibility._boundary(order, cursor_entity_id)
    ordering = ordering_sql(
        order,
        boundary,
        operation=visibility.operation,
        cursor_name_cte=candidate_proof is not None and candidate_proof.has_cursor,
    )
    # Count compact directories separately so the page can use its ordered
    # index without visiting every match for a window aggregate.
    page_include_total = include_total and not compact
    total_sql = "NULL::bigint" if compact else "CASE WHEN :include_total THEN count(*) OVER() END"
    inline_projection = bool(visibility.properties_in_scope and projected_fields)
    properties_col = ", entity_row.properties AS page_properties" if inline_projection else ""
    projection_sql, projection_params = fast_projected_properties_sql(
        "projected_source", projected_fields if inline_projection else ()
    )

    def page_select(from_clause: str, arm: str, restrict: str, limit_sql: str) -> str:
        return f"""
                SELECT entity_row.id, {ordering.sort_expression} AS sort_value,
                       entity_row.entity_type, entity_row.canonical_name,
                       entity_row.mention_count,
                       {total_sql} AS total_count,
                       entity_row.created_at, entity_row.updated_at
                       {properties_col}
                {from_clause}
                {ordering.join}
                {visibility.where_clause}
                {arm}
                {ordering.cursor_predicate}
                {restrict}
                ORDER BY {ordering.order_clause}
                {limit_sql}
                """

    def page_sql(restrict: str) -> str:
        if not visibility.arm_predicates or page_include_total:
            body = page_select(visibility.from_clause, "", restrict, "LIMIT :limit OFFSET :offset")
            return body
        # One ordered, limited read per owner arm (each walks the order's
        # index for its own rows), merged: the page never sorts Main.
        arms = " UNION ALL ".join(
            "("
            + page_select(visibility.table_from_clause, f"AND {arm}", restrict, "LIMIT :arm_limit")
            + ")"
            for arm in visibility.arm_predicates
        )
        return f"""SELECT * FROM ({arms}) page
            ORDER BY {ordering.output_order_clause}
            LIMIT :limit OFFSET :offset"""

    def page_rows(candidate_ids: list[uuid.UUID] | None) -> Sequence[Any]:
        restrict = (
            "AND entity_row.id = ANY(CAST(:order_candidate_ids AS uuid[]))"
            if candidate_ids is not None
            else ""
        )
        body = page_sql(restrict)
        if inline_projection:
            body = f"""SELECT page.id, page.sort_value, page.entity_type,
                    page.canonical_name, page.mention_count, page.total_count,
                    page.created_at, page.updated_at,
                    ({projection_sql}) AS projected_properties
                FROM ({body}) page
                CROSS JOIN LATERAL (
                    SELECT page.page_properties::jsonb AS properties OFFSET 0
                ) projected_source
                ORDER BY {ordering.output_order_clause}"""
        if candidate_proof is not None:
            reverse = "ASC" if order.direction == "desc" else "DESC"
            direction = "DESC" if order.direction == "desc" else "ASC"
            comparison = ">" if order.direction == "desc" else "<"
            body = f"""SELECT page.*, proof.candidate_count, proof.cutoff,
                    proof.owner_count, proof.cursor_ok,
                    (page.sort_value {comparison} proof.cutoff) AS inside_cutoff
                FROM (
                  SELECT (SELECT count(*) FROM ordered_entity_candidates) AS candidate_count,
                    (SELECT canonical_name FROM ordered_entity_candidates
                     ORDER BY canonical_name {reverse}, id DESC LIMIT 1) AS cutoff,
                    (SELECT count(*) FROM ordered_page_owners) AS owner_count,
                    (NOT :candidate_has_cursor OR EXISTS (
                      SELECT 1 FROM ordered_page_cursor
                    )) AS cursor_ok
                ) proof
                LEFT JOIN LATERAL ({body}) page ON TRUE
                ORDER BY page.sort_value {direction}, page.id ASC"""
        return visibility.session.execute(
            text(f"{visibility.with_clause}\n{body}"),
            {
                **visibility.params,
                **ordering.params,
                **projection_params,
                "limit": limit,
                "offset": offset,
                "arm_limit": limit + offset,
                "include_total": page_include_total,
                "order_candidate_ids": candidate_ids,
                "candidate_has_cursor": candidate_proof.has_cursor if candidate_proof else False,
            },
        ).all()

    # A short page of a property order reads its candidates from the
    # ordered sidecar index instead of sorting every entity of the type.
    candidates = None
    if (
        ordered_candidates
        and not page_include_total
        and not (visibility.selective and order.kind == "builtin")
        and (boundary is None or boundary.sort_value is not None)
    ):
        candidates = order_candidates(
            visibility.session,
            order,
            params=visibility.params,
            rows_needed=offset + limit,
            after=boundary.sort_value if boundary is not None else None,
        )
    raw_rows: Sequence[Any] | None = None
    if candidate_proof is not None:
        checked = page_rows(None)
        metadata = checked[0]
        if not metadata[-2]:
            raise ValueError("Cursor is no longer valid; restart from the first page")
        rows = [row for row in checked if row[0] is not None]
        complete = metadata[-5] < candidate_proof.window or (
            len(rows) >= limit and bool(rows[-1][-1])
        )
        if metadata[-3] > candidate_proof.owner_limit or not complete:
            return None
        raw_rows = rows
    elif candidates is not None:
        restricted = page_rows(candidates.entity_ids)
        if candidates.proves([row[1] for row in restricted], limit):
            raw_rows = restricted
    if raw_rows is None:
        raw_rows = page_rows(None)
    compact_total = visibility.count_without_window() if include_total and compact else None
    if inline_projection:
        projected_by_id = {row[0]: row[8] for row in raw_rows if isinstance(row[8], dict)}
        if not defer_protected_values:
            projected_by_id = overlay_readable_projected_values(
                visibility.session, projected_by_id, projected_fields
            )
    else:
        projected_by_id = projected_properties_by_id(
            visibility.session,
            [row[0] for row in raw_rows],
            project_id=visibility.params["project_id"],
            tenant_id=visibility.params["tenant_id"],
            fields=projected_fields,
            defer_protected_values=defer_protected_values,
        )
    return [
        EntityPageRow(
            entity_id=row[0],
            sort_value=row[1],
            entity_type=row[2],
            canonical_name=row[3],
            mention_count=row[4],
            projected_properties=projected_by_id.get(row[0]),
            total_count=(compact_total if compact else int(row[5]) if row[5] is not None else None),
            created_at=row[6],
            updated_at=row[7],
        )
        for row in raw_rows
    ]
