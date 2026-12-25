"""Raw SQL rendering helpers for set-based ontology property filters."""

from __future__ import annotations

from typing import Any


def scoped_property_value_predicate(
    *, alias: str, column: str, operator: str, values: list[Any], parameter: str
) -> tuple[str, dict[str, Any]]:
    """Compare values after an entity index has bounded the RLS-protected rows.

    The global candidate function recovers value-index pushdown through RLS.
    A bounded entity scope already has its entity/property index, so repeating
    that scan in the function only adds reads. Identifiers and operators here
    come from the filter renderer's validated, fixed vocabulary.
    """

    value_type = {
        "value_text": "text",
        "value_number": "numeric",
        "value_date": "date",
        "value_boolean": "boolean",
    }[column]
    expression = f"{alias}.{column}"
    if operator == "in":
        return f"AND {expression} = ANY(CAST(:{parameter} AS {value_type}[]))", {parameter: values}
    if operator == "between":
        return (
            f"AND {expression} BETWEEN CAST(:{parameter}_low AS {value_type}) "
            f"AND CAST(:{parameter}_high AS {value_type})",
            {f"{parameter}_low": values[0], f"{parameter}_high": values[1]},
        )
    if operator == "contains":
        return f"AND {expression} ILIKE :{parameter} ESCAPE '\\'", {parameter: values[0]}
    comparison = {"eq": "=", "neq": "<>", "gt": ">", "gte": ">=", "lt": "<", "lte": "<="}[operator]
    return f"AND {expression} {comparison} CAST(:{parameter} AS {value_type})", {
        parameter: values[0]
    }


def set_based_property_filter_sql(
    *,
    entity_alias: str,
    filter_entity_alias: str,
    property_alias: str,
    matches_alias: str,
    entity_ids_param: str,
    key_param: str,
    branch_guard: str,
    predicate: str,
    operation_guard: str,
    negated: bool,
) -> str:
    """Render one materialized property match set for a bounded entity cohort.

    ``operation_guard`` excludes records whose filtered property is denied for
    the read's operation; row-level security already withholds unreadable rows.
    """

    membership_operator = "NOT IN" if negated else "IN"
    return f"""{entity_alias}.id {membership_operator} (
        WITH {matches_alias} AS MATERIALIZED (
            SELECT {property_alias}.entity_id
            FROM ontology_property_values {property_alias}
            WHERE {property_alias}.entity_id = ANY(
                CAST(:{entity_ids_param} AS uuid[])
            )
              AND {branch_guard}
              AND ({property_alias}.project_id = :project_id) IS NOT FALSE
              AND ({property_alias}.tenant_id IS NULL
                   OR {property_alias}.tenant_id = :tenant_id)
              AND {property_alias}.property_name = :{key_param}
              {predicate}
        )
        SELECT {matches_alias}.entity_id
        FROM {matches_alias}
        JOIN entities {filter_entity_alias}
          ON {filter_entity_alias}.id = {matches_alias}.entity_id
        WHERE {filter_entity_alias}.project_id = :project_id
          AND ((:tenant_id IS NULL
                AND {filter_entity_alias}.tenant_id IS NULL)
               OR {filter_entity_alias}.tenant_id = :tenant_id)
          AND {operation_guard}
    )"""


__all__ = ["scoped_property_value_predicate", "set_based_property_filter_sql"]
