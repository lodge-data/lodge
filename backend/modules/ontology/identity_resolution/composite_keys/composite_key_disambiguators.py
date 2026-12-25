"""Repair diagnostics for divergent source-defined composite keys."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlmodel import Session


def disambiguating_property_stats(
    session: Session,
    *,
    params: dict[str, Any],
    selects: list[str],
    joins: list[str],
    component_columns: list[str],
    where_sql: str | None = None,
) -> list[dict[str, Any]]:
    values_expr = ", ".join(component_columns)
    not_null_predicate = " AND ".join(f"{column} IS NOT NULL" for column in component_columns)
    group_by = ", ".join(component_columns)
    where_sql = where_sql or _default_entity_where_sql()
    sql = f"""
        WITH raw_components AS (
            SELECT
                e.id AS entity_id,
                e.properties,
                {", ".join(selects)}
            FROM entities e
            {" ".join(joins)}
            WHERE {where_sql}
        ),
        entity_components AS (
            SELECT *, jsonb_build_array({values_expr}) AS block_key
            FROM raw_components
            WHERE {not_null_predicate}
        ),
        divergent_blocks AS (
            SELECT
                block_key,
                count(DISTINCT entity_id)::bigint AS entity_count,
                count(DISTINCT {_entity_payload_hash_expression()})::bigint AS payload_variants
            FROM entity_components
            GROUP BY block_key, {group_by}
            HAVING count(DISTINCT entity_id) > 1
               AND count(DISTINCT {_entity_payload_hash_expression()}) > 1
        ),
        divergent_rows AS (
            SELECT ec.*
            FROM entity_components ec
            JOIN divergent_blocks db ON db.block_key = ec.block_key
        ),
        property_rows AS (
            SELECT
                dr.block_key,
                prop.key AS property_key,
                NULLIF(btrim(regexp_replace(prop.value, '\\s+', ' ', 'g')), '') AS property_value,
                {_entity_payload_hash_expression()} AS payload_hash
            FROM divergent_rows dr
            CROSS JOIN LATERAL jsonb_each_text(
                coalesce(dr.properties::jsonb, '{{}}'::jsonb) - '_tabular'::text
            ) prop
        ),
        split_values AS (
            SELECT
                property_key,
                block_key,
                property_value,
                count(DISTINCT payload_hash)::bigint AS payload_variants
            FROM property_rows
            WHERE property_value IS NOT NULL
            GROUP BY property_key, block_key, property_value
        ),
        split_blocks AS (
            SELECT
                property_key,
                block_key,
                count(*)::bigint AS split_values,
                max(payload_variants)::bigint AS largest_payload_variants_after
            FROM split_values
            GROUP BY property_key, block_key
        )
        SELECT
            property_key,
            count(*)::bigint AS blocks_with_property,
            coalesce(
                sum(CASE WHEN largest_payload_variants_after <= 1 THEN 1 ELSE 0 END),
                0
            )::bigint AS resolved_divergent_blocks,
            coalesce(max(largest_payload_variants_after), 0)::bigint
                AS largest_payload_variants_after,
            coalesce(max(split_values), 0)::bigint AS largest_split_values
        FROM split_blocks
        GROUP BY property_key
        ORDER BY
            resolved_divergent_blocks DESC,
            blocks_with_property DESC,
            property_key ASC
        LIMIT 8
    """
    rows = session.execute(text(sql), params).all()
    return [
        {
            "property_path": [row.property_key],
            "blocks_with_property": int(row.blocks_with_property or 0),
            "resolved_divergent_blocks": int(row.resolved_divergent_blocks or 0),
            "largest_payload_variants_after": int(row.largest_payload_variants_after or 0),
            "largest_split_values": int(row.largest_split_values or 0),
        }
        for row in rows
    ]


def _entity_payload_hash_expression() -> str:
    return """
        md5((coalesce(properties::jsonb, '{}'::jsonb) - '_tabular'::text)::text)
    """


def _tenant_predicate_sql(alias: str) -> str:
    return f"((:tenant_id IS NULL AND {alias}.tenant_id IS NULL) OR {alias}.tenant_id = :tenant_id)"


def _default_entity_where_sql() -> str:
    predicates = [
        "e.project_id = :project_id",
        _tenant_predicate_sql("e"),
        "(:entity_type_name = '*' OR e.entity_type = :entity_type_name)",
        "e.archived_at IS NULL",
    ]
    return "\n              AND ".join(predicates)
