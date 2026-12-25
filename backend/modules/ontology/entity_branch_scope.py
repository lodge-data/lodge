"""Set-based branch overlay helpers for large explicit entity reads."""

from __future__ import annotations

from dataclasses import dataclass

from backend.core.ontology.branch_visibility import (
    branch_owned_sql,
    main_owned_sql,
)
from backend.core.ontology.branch_visibility_arms import main_arms_sql


@dataclass(frozen=True)
class EntityBranchScopeSql:
    """SQL fragments that replace per-entity branch ledger probes."""

    ctes: tuple[str, ...]
    entity_joins: str
    entity_predicate: str
    identity_alias: str | None
    identity_source: str | None
    # On Main, when merged branches' entities are Main: ``entity_predicate``
    # as disjoint arms (base, then members), so callers can read each arm
    # from its own index. Empty otherwise.
    main_arms: tuple[str, ...] = ()


def entity_branch_scope_sql(
    *,
    current_branch_selected: bool,
    set_based_entity_scope: bool,
    entity_ids_param: str,
    cte_prefix: str = "",
) -> EntityBranchScopeSql:
    """Build one bounded overlay/identity set for a large explicit cohort."""

    main_owned = main_owned_sql("entity_row", table="entities")
    branch_owned = branch_owned_sql(
        "entity_row", param="current_project_branch_id", table="entities"
    )

    arms = main_arms_sql("entity_row", table="entities")
    if not current_branch_selected and len(arms) > 1:
        return EntityBranchScopeSql(
            ctes=(),
            entity_joins="",
            entity_predicate=main_owned,
            identity_alias=None,
            identity_source=None,
            main_arms=tuple(arms),
        )
    if not current_branch_selected or not set_based_entity_scope:
        return EntityBranchScopeSql(
            ctes=(),
            entity_joins="",
            entity_predicate=f"""(
              (:current_project_branch_id IS NULL AND {main_owned})
              OR (
                :current_project_branch_id IS NOT NULL
                AND (
                  {branch_owned}
                  OR (
                    {main_owned}
                    AND NOT EXISTS (
                      SELECT 1
                      FROM project_branch_changes branch_change
                      WHERE branch_change.branch_id = :current_project_branch_id
                        AND branch_change.resource_kind = 'entity'
                        AND branch_change.logical_resource_id = entity_row.id
                    )
                  )
                )
              )
            )""",
            identity_alias=None,
            identity_source=None,
        )

    requested_name = f"{cte_prefix}branch_requested_entities"
    changes_name = f"{cte_prefix}branch_entity_changes"
    replaced_alias = f"{cte_prefix}branch_replacement"
    identity_alias = f"{cte_prefix}entity_branch_identity"
    requested_cte = f"""{requested_name} AS MATERIALIZED (
        SELECT unnest(CAST(:{entity_ids_param} AS uuid[])) AS entity_id
    )"""
    changes_cte = f"""{changes_name} AS MATERIALIZED (
        SELECT branch_change.resource_id, branch_change.logical_resource_id
        FROM {requested_name} requested
        JOIN project_branch_changes branch_change
          ON branch_change.branch_id = :current_project_branch_id
         AND branch_change.project_id = :project_id
         AND branch_change.resource_kind = 'entity'
         AND branch_change.resource_id = requested.entity_id
        WHERE branch_change.tenant_id IS NULL OR branch_change.tenant_id = :tenant_id
        UNION
        SELECT branch_change.resource_id, branch_change.logical_resource_id
        FROM {requested_name} requested
        JOIN project_branch_changes branch_change
          ON branch_change.branch_id = :current_project_branch_id
         AND branch_change.project_id = :project_id
         AND branch_change.resource_kind = 'entity'
         AND branch_change.logical_resource_id = requested.entity_id
        WHERE branch_change.tenant_id IS NULL OR branch_change.tenant_id = :tenant_id
    )"""
    return EntityBranchScopeSql(
        ctes=(requested_cte, changes_cte),
        entity_joins=f"""
          LEFT JOIN {changes_name} {replaced_alias}
            ON {replaced_alias}.logical_resource_id = entity_row.id
          LEFT JOIN {changes_name} {identity_alias}
            ON {identity_alias}.resource_id = entity_row.id
        """,
        entity_predicate=f"""(
          {branch_owned}
          OR (
            {main_owned}
            AND {replaced_alias}.logical_resource_id IS NULL
          )
        )""",
        identity_alias=identity_alias,
        identity_source=changes_name,
    )


__all__ = ["EntityBranchScopeSql", "entity_branch_scope_sql"]
