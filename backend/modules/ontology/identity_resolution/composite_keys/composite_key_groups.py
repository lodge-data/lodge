"""The entity groups one composite key would merge."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.ontology.identity_resolution.composite_keys.composite_key_scope import (
    entity_where_sql,
)
from backend.modules.ontology.identity_resolution.composite_keys.composite_key_sql import (
    component_expression,
    entity_payload_hash_expression,
    same_source_divergence_expression,
)
from backend.modules.ontology.identity_resolution.types import RELATED_ENTITY_COMPONENT_KIND

SAME_LINKED_RECORD = "same linked record"


@dataclass(frozen=True)
class CompositeKeyGroup:
    values: list[str]
    entity_ids: list[uuid.UUID]
    payload_variants: int
    #: Two rows of one source agree on the key and differ otherwise.
    same_source_divergence: bool


def composite_key_groups(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
    spec: dict[str, Any],
    compare_payloads: bool = True,
) -> list[CompositeKeyGroup]:
    """Every set of two or more live entities that agree on all of the key's components.

    ``compare_payloads=False`` skips hashing every entity's properties, for a
    caller that only needs the members: ``payload_variants`` is then 0 and
    ``same_source_divergence`` False.
    """

    components = list(spec.get("components") or [])
    params: dict[str, Any] = {
        "tenant_id": tenant_id,
        "project_id": project_id,
        "entity_type_name": entity_type_name,
    }
    joins: list[str] = []
    selects: list[str] = []
    component_columns: list[str] = []
    for index, component in enumerate(components):
        column_name = f"component_{index}"
        component_columns.append(column_name)
        expression = component_expression(
            session,
            component,
            index=index,
            joins=joins,
            params=params,
        )
        selects.append(f"{expression} AS {column_name}")

    payload_variants, same_source_divergence = (
        (
            f"count(DISTINCT {entity_payload_hash_expression()})::bigint",
            same_source_divergence_expression(),
        )
        if compare_payloads
        else ("0::bigint", "FALSE")
    )
    where_sql = entity_where_sql(spec, params)
    values_expr = ", ".join(component_columns)
    not_null_predicate = " AND ".join(f"{column} IS NOT NULL" for column in component_columns)
    group_by = ", ".join(component_columns)
    # Component SQL fragments are generated from normalized contract specs and bind params.
    sql = (  # nosec B608
        f"""
        WITH raw_components AS (
            SELECT
                e.id AS entity_id,
                e.properties,
                e.source_asset_id,
                {", ".join(selects)}
            FROM entities e
            {" ".join(joins)}
            WHERE {where_sql}
        ),
        entity_components AS (
            SELECT *
            FROM raw_components
            WHERE {not_null_predicate}
        )
        SELECT
            jsonb_build_array({values_expr}) AS composite_values,
            array_agg(DISTINCT entity_id ORDER BY entity_id) AS entity_ids,
            {payload_variants} AS payload_variants,
            {same_source_divergence} AS same_source_divergence
        FROM entity_components
        GROUP BY {group_by}
        HAVING count(DISTINCT entity_id) > 1
        ORDER BY count(DISTINCT entity_id) DESC, {group_by}
    """
    )
    rows = session.execute(text(sql), params).all()
    groups: list[CompositeKeyGroup] = []
    for row in rows:
        values = _coerce_values(row.composite_values)
        entity_ids = [_coerce_uuid(entity_id) for entity_id in row.entity_ids or []]
        if len(set(entity_ids)) > 1:
            groups.append(
                CompositeKeyGroup(
                    values=values,
                    entity_ids=entity_ids,
                    payload_variants=int(row.payload_variants or 0),
                    same_source_divergence=bool(row.same_source_divergence),
                )
            )
    return groups


def disclosable_values(spec: dict[str, Any], group: CompositeKeyGroup) -> list[str]:
    """The group's values as evidence that anyone who reads the pair may see.

    The run reads every link, so it can match on a record that a reader of the
    pair has no access to. The evidence says the pair shares a linked record
    without naming it.
    """

    return [
        SAME_LINKED_RECORD if component["kind"] == RELATED_ENTITY_COMPONENT_KIND else value
        for component, value in zip(spec["components"], group.values, strict=True)
    ]


def _coerce_values(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value]
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return [value]
        if isinstance(parsed, list):
            return [str(item) for item in parsed]
    return [str(value)]


def _coerce_uuid(value: object) -> uuid.UUID:
    if isinstance(value, uuid.UUID):
        return value
    return uuid.UUID(str(value))


__all__ = [
    "SAME_LINKED_RECORD",
    "CompositeKeyGroup",
    "composite_key_groups",
    "disclosable_values",
]
