"""SQL fragments for DAG-aware relationship endpoint compatibility."""

from __future__ import annotations

from backend.modules.ontology.e2e_path_audit.shared import tenant_predicate_sql


def entity_type_ancestry_cte_sql() -> str:
    """Expand every active project type to itself and each DAG ancestor."""

    return f"""
        entity_type_ancestry AS (
            SELECT
                type_definition.name AS descendant_type,
                type_definition.name AS ancestor_type,
                type_definition.parent_type
            FROM entity_type_definitions type_definition
            WHERE type_definition.project_id = :project_id
              AND {tenant_predicate_sql("type_definition")}
              AND type_definition.deprecated_at IS NULL

            UNION

            SELECT
                ancestry.descendant_type,
                parent_type_definition.name AS ancestor_type,
                parent_type_definition.parent_type
            FROM entity_type_ancestry ancestry
            JOIN entity_type_definitions parent_type_definition
              ON parent_type_definition.project_id = :project_id
             AND {tenant_predicate_sql("parent_type_definition")}
             AND parent_type_definition.name = ancestry.parent_type
             AND parent_type_definition.deprecated_at IS NULL
        )
    """


def endpoint_type_mismatch_predicate_sql() -> str:
    """Return true when either endpoint is outside its declared type family."""

    return """
        (
            d.from_entity_type != '*'
            AND d.from_entity_type != f.entity_type
            AND NOT EXISTS (
                SELECT 1
                FROM entity_type_ancestry from_ancestry
                WHERE from_ancestry.descendant_type = f.entity_type
                  AND from_ancestry.ancestor_type = d.from_entity_type
            )
        )
        OR (
            d.to_entity_type != '*'
            AND d.to_entity_type != t.entity_type
            AND NOT EXISTS (
                SELECT 1
                FROM entity_type_ancestry to_ancestry
                WHERE to_ancestry.descendant_type = t.entity_type
                  AND to_ancestry.ancestor_type = d.to_entity_type
            )
        )
    """


__all__ = [
    "endpoint_type_mismatch_predicate_sql",
    "entity_type_ancestry_cte_sql",
]
