"""Bounded mapping-driven assertion candidate SQL for stale cleanup."""

from __future__ import annotations

import uuid

from backend.core.ontology.branch_visibility import same_scope_sql


def assertion_page_ctes(
    *,
    assertion_namespaces: str,
    tenant_id: uuid.UUID | None,
    assertions_done: bool,
    has_cursor: bool,
    page_size: int,
    delete_all_in_scope: bool,
    affected_filter: str = "TRUE",
) -> str:
    """Return source-indexed assertion page, cursor, and stale-filter CTEs.

    ``assertion_namespaces`` is the builder-owned SQL array of the scope's
    ``branch_scope_id`` values (``owned_namespace_ids_sql``).
    """

    tenant_filter = (
        "AND contribution.tenant_id IS NULL"
        if tenant_id is None
        else "AND contribution.tenant_id = :tenant_id"
    )
    source_cursor_filter = (
        "AND (contribution.row_key, contribution.id) >= "
        "(:assertion_row_key_after, :assertion_contribution_after)"
        if has_cursor
        else ""
    )
    assertion_cursor_filter = (
        "AND candidate.assertion_id >= CASE "
        "WHEN (contribution.row_key, contribution.id) = "
        "(:assertion_row_key_after, :assertion_contribution_after) "
        "THEN :assertion_after ELSE '00000000-0000-0000-0000-000000000000'::uuid END "
        "AND ((contribution.row_key, contribution.id) <> "
        "(:assertion_row_key_after, :assertion_contribution_after) "
        "OR candidate.assertion_id <> :assertion_after)"
        if has_cursor
        else ""
    )
    contribution_in_scope = same_scope_sql(
        "contribution.project_branch_id",
        ":project_branch_id",
        left_table="entity_tabular_contributions",
    )
    return f"""
        assertion_page AS MATERIALIZED (
            SELECT assertion.branch_scope_id,
                   assertion.assertion_id,
                   assertion.relationship_id,
                   contribution.id AS entity_tabular_contribution_id,
                   contribution.row_key AS assertion_row_key
            FROM entity_tabular_contributions contribution
            JOIN LATERAL (
                SELECT candidate.branch_scope_id,
                       candidate.assertion_id,
                       candidate.relationship_id,
                       candidate.project_branch_id
                FROM tabular_relationship_assertions candidate
                WHERE candidate.entity_tabular_contribution_id = contribution.id
                  -- The scope owns both the candidate and its contribution.
                  AND candidate.branch_scope_id = ANY({assertion_namespaces})
                  {assertion_cursor_filter}
                ORDER BY candidate.assertion_id
                LIMIT {page_size}
            ) assertion ON TRUE
            WHERE contribution.project_id = :project_id
              {"AND FALSE" if assertions_done else ""}
              {source_cursor_filter}
              {tenant_filter}
              AND {contribution_in_scope}
              AND contribution.mapping_id = :mapping_id
              AND {affected_filter}
            ORDER BY contribution.row_key, contribution.id, assertion.assertion_id
            LIMIT {page_size}
        ),
        assertion_cursor AS MATERIALIZED (
            SELECT assertion.entity_tabular_contribution_id,
                   assertion.assertion_row_key,
                   assertion.assertion_id,
                   count(*) OVER () AS scanned_count
            FROM assertion_page assertion
            ORDER BY assertion.assertion_row_key DESC,
                     assertion.entity_tabular_contribution_id DESC,
                     assertion.assertion_id DESC
            LIMIT 1
        ),
        stale_assertions AS MATERIALIZED (
            SELECT assertion.* FROM assertion_page assertion
            WHERE {"TRUE OR" if delete_all_in_scope else ""} NOT EXISTS (
                  SELECT 1
                  FROM LATERAL (
                      SELECT 1
                      FROM tabular_materialization_run_keys active_assertion
                      WHERE active_assertion.run_id = :active_assertion_run_id
                        AND active_assertion.generation = :active_key_generation
                        AND active_assertion.kind = 'assertion_id'
                        AND active_assertion.key = assertion.assertion_id::text
                      LIMIT 1
                  ) active_assertion_key
              )
        )
        """


def disabled_assertion_page_ctes() -> str:
    return """
        assertion_page AS MATERIALIZED (
            SELECT NULL::uuid AS branch_scope_id,
                   NULL::uuid AS assertion_id,
                   NULL::uuid AS entity_tabular_contribution_id,
                   NULL::text AS assertion_row_key
            WHERE FALSE
        ),
        assertion_cursor AS MATERIALIZED (
            SELECT NULL::uuid AS entity_tabular_contribution_id,
                   NULL::text AS assertion_row_key,
                   NULL::uuid AS assertion_id,
                   NULL::bigint AS scanned_count
            WHERE FALSE
        ),
        stale_assertions AS MATERIALIZED (
            SELECT NULL::uuid AS branch_scope_id,
                   NULL::uuid AS assertion_id,
                   NULL::uuid AS relationship_id,
                   NULL::uuid AS entity_tabular_contribution_id,
                   NULL::text AS assertion_row_key
            WHERE FALSE
        )
        """


__all__ = ["assertion_page_ctes", "disabled_assertion_page_ctes"]
