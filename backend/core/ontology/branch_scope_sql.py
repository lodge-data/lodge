"""Raw-SQL predicates for the ambient project-branch scope.

Each Main arm is ``branch_visibility.main_owned_sql``; pass ``table`` so a
table whose merged branches count as Main gets its membership arm.
"""

from __future__ import annotations

import uuid

from backend.core.ontology.branch_visibility import branch_owned_sql, main_owned_sql

# The table behind each overlay resource kind, so the Main arm of an overlay
# counts the rows Main owns for that table (branch_visibility.main_owned_sql).
_RESOURCE_KIND_TABLES = {
    "entity": "entities",
    "relationship": "entity_relationships",
    "document": "documents",
}


def current_project_branch_id() -> uuid.UUID | None:
    from backend.core.ontology.branch_scope import current_project_branch_id as current

    return current()


def branch_overlay_predicate_sql(
    alias: str,
    *,
    column: str = "project_branch_id",
    table: str | None = None,
    resource_kind: str | None = None,
) -> str:
    """Rows visible in the current scope: Main's, plus the branch's inside a branch.

    With ``resource_kind`` (the branch-ledger kind of ``alias``'s rows), Main's
    rows the branch replaced with a working copy or deleted are hidden, as the
    ORM's ``branch_scope_clause`` hides them. On Main the predicate binds no
    parameter either way.
    """

    main = main_owned_sql(alias, table=table, column=column)
    if current_project_branch_id() is None:
        return main
    branch = branch_owned_sql(alias, param="current_project_branch_id", column=column)
    if resource_kind is None:
        return f"({main} OR {branch})"
    unreplaced = unreplaced_by_branch_sql(alias, resource_kind=resource_kind, column=column)
    return f"({branch} OR ({main} AND {unreplaced}))"


def branch_resource_overlay_predicate_sql(
    alias: str,
    *,
    resource_kind: str,
    column: str = "project_branch_id",
    id_column: str = "id",
    table: str | None = None,
) -> str:
    """Return a raw-SQL overlay predicate that hides replaced Main rows."""

    main = main_owned_sql(
        alias,
        table=table or _RESOURCE_KIND_TABLES.get(resource_kind),
        column=column,
    )
    branch = branch_owned_sql(alias, param="current_project_branch_id", column=column)
    escaped_kind = resource_kind.replace("'", "''")
    return f"""(
        (:current_project_branch_id IS NULL AND {main})
        OR (
            :current_project_branch_id IS NOT NULL
            AND (
                {branch}
                OR (
                    {main}
                    AND NOT EXISTS (
                        SELECT 1
                        FROM project_branch_changes branch_change
                        WHERE branch_change.branch_id = :current_project_branch_id
                          AND branch_change.resource_kind = '{escaped_kind}'
                          AND branch_change.logical_resource_id = {alias}.{id_column}
                    )
                )
            )
        )
    )""".strip()


def unreplaced_by_branch_sql(
    alias: str,
    *,
    resource_kind: str,
    column: str = "project_branch_id",
    id_column: str = "id",
) -> str:
    """The overlay's replacement test alone: rows the current branch has not replaced.

    For a reader that already keeps only Main's and the current branch's rows
    (per-owner arms): repeating the owner ``OR`` of the overlay changes no row
    but makes the planner size Main as every branch's rows. On Main no row is
    replaced (the change lookup matches no branch).
    """

    branch = branch_owned_sql(alias, param="current_project_branch_id", column=column)
    escaped_kind = resource_kind.replace("'", "''")
    return f"""({branch} OR NOT EXISTS (
        SELECT 1
        FROM project_branch_changes branch_change
        WHERE branch_change.branch_id = :current_project_branch_id
          AND branch_change.resource_kind = '{escaped_kind}'
          AND branch_change.logical_resource_id = {alias}.{id_column}
    ))"""


def exact_branch_predicate_sql(
    alias: str,
    *,
    column: str = "project_branch_id",
    table: str | None = None,
) -> str:
    """Rows owned by exactly the current scope: Main's on Main, else the branch's."""

    if current_project_branch_id() is None:
        return main_owned_sql(alias, table=table, column=column)
    return branch_owned_sql(alias, column=column)


def branch_scope_sql_params() -> dict[str, uuid.UUID | None]:
    branch_id = current_project_branch_id()
    return {
        "current_project_branch_id": branch_id,
        "project_branch_id": branch_id,
    }


__all__ = [
    "branch_overlay_predicate_sql",
    "branch_resource_overlay_predicate_sql",
    "branch_scope_sql_params",
    "exact_branch_predicate_sql",
    "unreplaced_by_branch_sql",
]
