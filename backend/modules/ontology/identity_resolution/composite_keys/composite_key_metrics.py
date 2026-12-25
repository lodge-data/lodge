"""Composite source-key coverage metrics for identity-resolution audits."""

from __future__ import annotations

import uuid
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


def composite_key_coverage_stats(
    session: Session,
    *,
    project: Project,
    entity_type: str,
    contract: EntityResolutionContract,
    entity_count: int,
    stop_after_clean_key: bool = False,
) -> dict[str, dict[str, Any]]:
    stats: dict[str, dict[str, Any]] = {}
    for spec in entity_unique_composite_key_specs(contract):
        key_name = str(spec["name"])
        item = _composite_key_stat(
            session,
            project=project,
            entity_type=entity_type,
            spec=spec,
            entity_count=entity_count,
        )
        denominator = int(item.get("entities_in_scope") or entity_count)
        item["coverage_ratio"] = _ratio(int(item["entities_with_complete_key"]), denominator)
        stats[key_name] = item
        if stop_after_clean_key and _clean_complete_key(item):
            break
    return stats


def _clean_complete_key(item: dict[str, Any]) -> bool:
    return (
        float(item.get("coverage_ratio") or 0.0) >= 0.999999
        and int(item.get("candidate_pairs") or 0) == 0
    )


def _composite_key_stat(
    session: Session,
    *,
    project: Project,
    entity_type: str,
    spec: dict[str, Any],
    entity_count: int,
) -> dict[str, Any]:
    components = list(spec.get("components") or [])
    if not components:
        return _empty_composite_stat(0)
    params: dict[str, Any] = {**_base_params(project), "entity_type_name": entity_type}
    source_identity_stat = _source_identity_key_stat(
        session,
        spec=spec,
        components=components,
        params=params,
        entity_count=entity_count,
    )
    if source_identity_stat is not None:
        return source_identity_stat
    joins: list[str] = []
    selects: list[str] = []
    component_columns: list[str] = []
    for index, component in enumerate(components):
        column_name = f"component_{index}"
        component_columns.append(column_name)
        selects.append(
            f"{component_expression(session, component, index=index, joins=joins, params=params)} "
            f"AS {column_name}"
        )
    distinct_entity_counts = _requires_distinct_entity_counts(components)
    row = session.execute(
        text(
            _composite_stat_sql(
                selects=selects,
                joins=joins,
                group_by=component_columns,
                where_sql=entity_where_sql(spec, params),
                distinct_entity_counts=distinct_entity_counts,
            )
        ),
        params,
    ).one()
    entities_in_scope = int(row.entities_in_scope or 0)
    return {
        "component_count": len(components),
        "entities_in_scope": entities_in_scope,
        "entities_with_complete_key": int(row.entities_with_complete_key or 0),
        "distinct_key_values": int(row.distinct_key_values or 0),
        "duplicate_blocks": int(row.duplicate_blocks or 0),
        "duplicate_entities": int(row.duplicate_entities or 0),
        "largest_duplicate_block": int(row.largest_duplicate_block or 0),
        "candidate_pairs": int(row.candidate_pairs or 0),
        "coverage_ratio": _ratio(int(row.entities_with_complete_key or 0), entities_in_scope),
    }


def _source_identity_key_stat(
    session: Session,
    *,
    spec: dict[str, Any],
    components: list[dict[str, Any]],
    params: dict[str, Any],
    entity_count: int,
) -> dict[str, Any] | None:
    if not _source_identity_key_matches_mapping(session, spec=spec, components=components):
        return None
    where_sql = _source_identity_key_where_sql(spec, params)
    row = session.execute(
        text(_source_identity_key_stat_sql(where_sql=where_sql)),
        params,
    ).one()
    entities_in_scope = int(row.entities_in_scope or 0)
    if entities_in_scope == 0 and entity_count > 0:
        return None
    if int(row.entities_with_complete_key or 0) != entities_in_scope:
        return None
    return {
        "component_count": len(components),
        "entities_in_scope": entities_in_scope,
        "entities_with_complete_key": int(row.entities_with_complete_key or 0),
        "distinct_key_values": int(row.distinct_key_values or 0),
        "duplicate_blocks": int(row.duplicate_blocks or 0),
        "duplicate_entities": int(row.duplicate_entities or 0),
        "largest_duplicate_block": int(row.largest_duplicate_block or 0),
        "candidate_pairs": int(row.candidate_pairs or 0),
        "coverage_ratio": _ratio(int(row.entities_with_complete_key or 0), entities_in_scope),
    }


def _source_identity_key_where_sql(spec: dict[str, Any], params: dict[str, Any]) -> str:
    source = spec["source"]
    datatable_id = _uuid_or_none(source.get("datatable_id"))
    mapping_id = _uuid_or_none(source.get("mapping_id"))
    if datatable_id is None or mapping_id is None:
        raise AssertionError("validated source identity spec lost mapping scope")
    params["source_scope_asset_id"] = datatable_id
    params["source_scope_mapping_id"] = mapping_id
    predicates = [
        "e.project_id = :project_id",
        _tenant_predicate_sql("e"),
        "(:entity_type_name = '*' OR e.entity_type = :entity_type_name)",
        "e.source_asset_id = :source_scope_asset_id",
        "e.source_mapping_id = :source_scope_mapping_id",
        "e.archived_at IS NULL",
    ]
    return "\n              AND ".join(predicates)


def _source_identity_key_stat_sql(*, where_sql: str) -> str:
    return f"""
        WITH scoped_totals AS (
            SELECT
                count(*)::bigint AS entities_in_scope,
                count(*) FILTER (
                    WHERE e.source_identity_key IS NOT NULL
                      AND e.source_identity_key != ''
                )::bigint AS entities_with_complete_key
            FROM entities e
            WHERE {where_sql}
        ),
        keyed AS (
            SELECT
                e.source_asset_id,
                e.source_identity_key,
                count(*)::bigint AS entity_count
            FROM entities e
            WHERE {where_sql}
              AND e.source_identity_key IS NOT NULL
              AND e.source_identity_key != ''
            GROUP BY e.source_asset_id, e.source_identity_key
        ),
        duplicate_blocks AS (
            SELECT entity_count
            FROM keyed
            WHERE entity_count > 1
        )
        SELECT
            (SELECT entities_in_scope FROM scoped_totals) AS entities_in_scope,
            (SELECT entities_with_complete_key FROM scoped_totals)
                AS entities_with_complete_key,
            (SELECT count(*)::bigint FROM keyed) AS distinct_key_values,
            count(*)::bigint AS duplicate_blocks,
            coalesce(sum(entity_count), 0)::bigint AS duplicate_entities,
            coalesce(max(entity_count), 0)::bigint AS largest_duplicate_block,
            coalesce(sum(entity_count - 1), 0)::bigint AS candidate_pairs
        FROM duplicate_blocks
    """


def _source_identity_key_matches_mapping(
    session: Session,
    *,
    spec: dict[str, Any],
    components: list[dict[str, Any]],
) -> bool:
    source = spec.get("source")
    if not isinstance(source, dict) or source.get("kind") != "tabular_mapping":
        return False
    if not components or components[0].get("kind") != "source_asset_id":
        return False
    mapping_id = _uuid_or_none(source.get("mapping_id"))
    datatable_id = _uuid_or_none(source.get("datatable_id"))
    if mapping_id is None or datatable_id is None:
        return False
    row = (
        session.execute(
            text(
                """
            SELECT mapping_config
            FROM tabular_ontology_mappings
            WHERE id = :mapping_id
              AND datatable_id = :datatable_id
            """
            ),
            {"mapping_id": mapping_id, "datatable_id": datatable_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        return False
    mapping_config = dict(row["mapping_config"] or {})
    identity_columns = [
        str(column) for column in mapping_config.get("identity_columns") or [] if str(column)
    ]
    return bool(identity_columns)


def _uuid_or_none(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


def _tenant_predicate_sql(alias: str) -> str:
    return f"((:tenant_id IS NULL AND {alias}.tenant_id IS NULL) OR {alias}.tenant_id = :tenant_id)"


def _composite_stat_sql(
    *,
    selects: list[str],
    joins: list[str],
    group_by: list[str],
    where_sql: str,
    distinct_entity_counts: bool,
) -> str:
    not_null_predicate = " AND ".join(f"{column} IS NOT NULL" for column in group_by)
    group_by_sql = ", ".join(group_by)
    row_count_sql = "count(DISTINCT entity_id)" if distinct_entity_counts else "count(*)"
    return f"""
        WITH raw_components AS (
            SELECT
                e.id AS entity_id,
                {", ".join(selects)}
            FROM entities e
            {" ".join(joins)}
            WHERE {where_sql}
        ),
        entity_components AS (
            SELECT *
            FROM raw_components
            WHERE {not_null_predicate}
        ),
        keyed AS (
            SELECT
                {group_by_sql},
                {row_count_sql}::bigint AS entity_count
            FROM entity_components
            GROUP BY {group_by_sql}
        ),
        duplicate_blocks AS (
            SELECT entity_count
            FROM keyed
            WHERE entity_count > 1
        )
        SELECT
            (SELECT {row_count_sql}::bigint FROM raw_components)
                AS entities_in_scope,
            (SELECT {row_count_sql}::bigint FROM entity_components)
                AS entities_with_complete_key,
            (SELECT count(*)::bigint FROM keyed) AS distinct_key_values,
            count(*)::bigint AS duplicate_blocks,
            coalesce(sum(entity_count), 0)::bigint AS duplicate_entities,
            coalesce(max(entity_count), 0)::bigint AS largest_duplicate_block,
            coalesce(sum(entity_count - 1), 0)::bigint AS candidate_pairs
        FROM duplicate_blocks
    """


def _requires_distinct_entity_counts(components: list[dict[str, Any]]) -> bool:
    return any(str(component.get("kind") or "") == "identifier" for component in components)


def _empty_composite_stat(component_count: int) -> dict[str, Any]:
    return {
        "component_count": component_count,
        "entities_in_scope": 0,
        "entities_with_complete_key": 0,
        "distinct_key_values": 0,
        "duplicate_blocks": 0,
        "duplicate_entities": 0,
        "largest_duplicate_block": 0,
        "candidate_pairs": 0,
        "coverage_ratio": 0.0,
    }


def _ratio(numerator: int, denominator: int) -> float:
    if denominator <= 0:
        return 0.0
    return round(numerator / denominator, 6)


def _base_params(project: Project) -> dict[str, Any]:
    return {"project_id": project.id, "tenant_id": project.tenant_id}
