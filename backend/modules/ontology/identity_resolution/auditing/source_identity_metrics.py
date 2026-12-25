"""Source-identity union coverage metrics for resolution audits."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.composite_keys.composite_key_scope import (
    entity_where_sql,
)
from backend.modules.ontology.identity_resolution.composite_keys.composite_key_sql import (
    component_expression,
)
from backend.modules.ontology.identity_resolution.types import entity_unique_composite_key_specs


def source_identity_union_coverage(
    session: Session,
    project: Project,
    *,
    entity_type: str,
    contract: EntityResolutionContract,
    namespaces: list[str],
) -> int:
    selectors: list[str] = []
    params: dict[str, Any] = {"project_id": project.id, "tenant_id": project.tenant_id}
    if namespaces:
        params["entity_type"] = entity_type
        params["namespaces"] = namespaces
        selectors.append(_identifier_claim_selector())
    for spec_index, spec in enumerate(entity_unique_composite_key_specs(contract)):
        selector, selector_params = _complete_composite_entity_selector(
            session,
            project,
            entity_type=entity_type,
            spec=spec,
            prefix=f"composite_{spec_index}",
        )
        selectors.append(selector)
        params.update(selector_params)
    if not selectors:
        return 0
    row = session.execute(
        text(
            f"""
            WITH source_identity_entities AS (
                {" UNION ".join(selectors)}
            )
            SELECT count(DISTINCT entity_id)::bigint AS entity_count
            FROM source_identity_entities
            """
        ),
        params,
    ).one()
    return int(row.entity_count or 0)


def _identifier_claim_selector() -> str:
    return """
        SELECT DISTINCT c.entity_id
        FROM entity_identifier_claims c
        JOIN entities e ON e.id = c.entity_id
        WHERE c.project_id = :project_id
          AND ((:tenant_id IS NULL AND c.tenant_id IS NULL) OR c.tenant_id = :tenant_id)
          AND c.revoked_at IS NULL
          AND c.entity_id IS NOT NULL
          AND c.entity_type_name = :entity_type
          AND c.namespace_name = ANY(:namespaces)
          AND e.project_id = :project_id
          AND e.entity_type = :entity_type
          AND e.archived_at IS NULL
    """


def _complete_composite_entity_selector(
    session: Session,
    project: Project,
    *,
    entity_type: str,
    spec: dict[str, Any],
    prefix: str,
) -> tuple[str, dict[str, Any]]:
    components = list(spec.get("components") or [])
    if not components:
        return "SELECT NULL::uuid AS entity_id WHERE false", {}
    local_params: dict[str, Any] = {
        "project_id": project.id,
        "tenant_id": project.tenant_id,
        "entity_type_name": entity_type,
    }
    joins: list[str] = []
    selects: list[str] = []
    component_columns: list[str] = []
    for index, component in enumerate(components):
        column_name = f"component_{index}"
        component_columns.append(column_name)
        expression = component_expression(
            session, component, index=index, joins=joins, params=local_params
        )
        selects.append(f"{expression} AS {column_name}")
    raw_sql = f"""
        SELECT DISTINCT entity_id
        FROM (
            SELECT
                e.id AS entity_id,
                {", ".join(selects)}
            FROM entities e
            {" ".join(joins)}
            WHERE {entity_where_sql(spec, local_params)}
        ) composite_source
        WHERE {" AND ".join(f"{column} IS NOT NULL" for column in component_columns)}
    """
    return _namespace_sql_params(
        raw_sql,
        local_params,
        shared_names={"project_id", "tenant_id"},
        prefix=prefix,
    )


def _namespace_sql_params(
    sql: str,
    params: dict[str, Any],
    *,
    shared_names: set[str],
    prefix: str,
) -> tuple[str, dict[str, Any]]:
    namespaced: dict[str, Any] = {}
    for name in sorted((set(params) - shared_names), key=len, reverse=True):
        namespaced_name = f"{prefix}_{name}"
        sql = sql.replace(f":{name}", f":{namespaced_name}")
        namespaced[namespaced_name] = params[name]
    return sql, namespaced
