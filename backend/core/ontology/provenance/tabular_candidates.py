"""Bounded source evidence pages, without expanding the property write index."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import main_owned_sql, same_scope_sql
from backend.modules.ontology.tabular_mapping.materialization.canonical_name_provenance import (
    NAME_WHITESPACE,
)

# Both source tables (tabular contributions, time-series source refs) are
# layered: a merged branch's source rows keep its label but are Main's.
_SOURCE_TABLE = "entity_tabular_contributions"


def _same_as_source(alias: str, table: str) -> str:
    """``alias`` has the same branch owner as the ``source`` row it joins."""
    return same_scope_sql(
        f"{alias}.project_branch_id",
        "source.project_branch_id",
        left_table=table,
        right_table=_SOURCE_TABLE,
    )


# Mapping approval is versioned by mapping ID. Its most recent attempt must
# have accepted the current configuration before its sources explain outputs.
_MAPPING = f"""
JOIN tabular_ontology_mappings m ON m.id = source.mapping_id
 AND m.tenant_id IS NOT DISTINCT FROM source.tenant_id
 AND m.project_id = source.project_id
 AND {_same_as_source("m", "tabular_ontology_mappings")}
 AND m.datatable_id = source.datatable_id AND m.status = 'active'
JOIN LATERAL (
 SELECT r.id, r.datatable_id, r.source_transaction_id, r.actor_id,
        r.status, r.schema_fingerprint, r.completed_at,
        r.execution_options->'output_repair' AS repair_plan,
        r.execution_options->'large_run_policy'->'effective'->>'property_provenance_mode'
          AS property_provenance_mode
 FROM tabular_ontology_materialization_runs r
 WHERE r.mapping_id = m.id AND r.project_id = m.project_id
 AND r.tenant_id IS NOT DISTINCT FROM m.tenant_id
 AND {
    same_scope_sql(
        "r.project_branch_id",
        "m.project_branch_id",
        left_table="tabular_ontology_materialization_runs",
        right_table="tabular_ontology_mappings",
    )
}
 ORDER BY r.created_at DESC, r.id DESC LIMIT 1
) accepted ON accepted.status = 'completed'
 AND accepted.datatable_id = m.datatable_id
 AND accepted.schema_fingerprint = m.schema_fingerprint
 AND accepted.completed_at >= m.updated_at
JOIN entities e ON e.id = source.entity_id AND e.project_id = source.project_id
 AND e.tenant_id IS NOT DISTINCT FROM source.tenant_id AND e.archived_at IS NULL
 AND ({main_owned_sql("e", table="entities")} OR e.project_branch_id = CAST(:branch_id AS uuid))
JOIN data_tables t ON t.id = source.datatable_id AND t.project_id = source.project_id
 AND t.tenant_id IS NOT DISTINCT FROM source.tenant_id AND t.archived_at IS NULL
 AND ({main_owned_sql("t", table="data_tables")} OR t.project_branch_id = CAST(:branch_id AS uuid))
"""
_SCOPE = f"""
source.entity_id = ANY(CAST(:entity_ids AS uuid[]))
AND source.project_id = :project_id
AND source.tenant_id IS NOT DISTINCT FROM CAST(:tenant_id AS uuid)
AND {
    same_scope_sql(
        "source.project_branch_id",
        "CAST(:branch_id AS uuid)",
        left_table=_SOURCE_TABLE,
        right_table="entities",
    )
}
AND (CAST(:source_ref_id AS uuid) IS NULL OR source.id = CAST(:source_ref_id AS uuid))
"""
_CURSOR = """
AND (CAST(:cursor_time AS timestamp) IS NULL OR
 (source.created_at, source.id) < (CAST(:cursor_time AS timestamp), CAST(:cursor_id AS uuid)))
ORDER BY source.created_at DESC, source.id DESC LIMIT :page_limit
"""

_SCALAR = (
    """
SELECT to_jsonb(source) AS source, jsonb_build_object('id', producer.id,
       'source_transaction_id', producer.source_transaction_id,
       'actor_id', producer.actor_id) AS producer,
       snapshot.schema_snapshot AS source_schema,
       m.mapping_config AS config, m.version AS mapping_version,
       accepted.id AS accepted_run_id
FROM entity_tabular_contributions source
"""
    + _MAPPING
    + f"""
JOIN tabular_ontology_materialization_runs producer ON producer.id = source.materialization_run_id
 AND producer.mapping_id = source.mapping_id AND producer.project_id = source.project_id
 AND producer.datatable_id = source.datatable_id
 AND producer.tenant_id IS NOT DISTINCT FROM source.tenant_id
 AND {_same_as_source("producer", "tabular_ontology_materialization_runs")}
JOIN data_table_transactions snapshot ON snapshot.id = source.source_transaction_id
 AND snapshot.datatable_id = source.datatable_id
 AND snapshot.tenant_id IS NOT DISTINCT FROM source.tenant_id
WHERE """
    + _SCOPE
    + f"""
AND source.relationship_id IS NULL AND source.error IS NULL
AND source.source_transaction_id IS NOT NULL
AND COALESCE(accepted.property_provenance_mode, m.mapping_config->>'property_provenance_mode',
    CASE WHEN m.mapping_config->>'aggregation' = 'time_series'
         THEN 'row' ELSE 'property' END) = 'row'
AND (source.output_locator->'properties') ? :property_name
AND (:property_name = 'canonical_name'
 OR EXISTS (SELECT 1 FROM jsonb_array_elements(m.mapping_config->'property_mappings') p
            WHERE btrim(p->>'property', :name_whitespace) = :property_name))
AND (:deduplicate = false OR NOT EXISTS (
 SELECT 1 FROM ontology_property_provenance physical
 WHERE physical.entity_tabular_contribution_id = source.id
 AND physical.entity_id = source.entity_id AND physical.source_kind = 'datatable'
 AND physical.source_id = source.datatable_id
 AND physical.source_transaction_id = source.source_transaction_id
 AND physical.property_name = :property_name AND physical.target_kind = 'entity_property'
 AND physical.project_id = source.project_id
 AND physical.tenant_id IS NOT DISTINCT FROM source.tenant_id
 AND {_same_as_source("physical", "ontology_property_provenance")}
))
"""
    + _CURSOR
)

_SERIES = (
    """
SELECT to_jsonb(source) AS source, jsonb_build_object('id',
       CASE WHEN accepted.repair_plan IS NULL THEN accepted.id ELSE publication.id END,
       'source_transaction_id', accepted.source_transaction_id,
       'actor_id', CASE WHEN accepted.repair_plan IS NULL
           THEN accepted.actor_id ELSE publication.actor_id END) AS producer,
       m.mapping_config AS config, m.version AS mapping_version,
       accepted.id AS accepted_run_id, to_jsonb(definition) AS definition,
       to_jsonb(coverage) AS coverage, accepted.repair_plan,
       published.properties AS published_properties
FROM entity_timeseries_source_refs source
"""
    + _MAPPING
    + f"""
JOIN data_table_transactions snapshot ON snapshot.id = accepted.source_transaction_id
 AND snapshot.datatable_id = source.datatable_id
 AND snapshot.tenant_id IS NOT DISTINCT FROM source.tenant_id
LEFT JOIN entity_timeseries_source_ref_coverage coverage
 ON coverage.mapping_id = source.mapping_id AND coverage.project_id = source.project_id
 AND coverage.tenant_id IS NOT DISTINCT FROM source.tenant_id
 AND {_same_as_source("coverage", "entity_timeseries_source_ref_coverage")}
LEFT JOIN entity_timeseries_property_definitions definition
 ON definition.mapping_id = source.mapping_id AND definition.project_id = source.project_id
 AND definition.tenant_id IS NOT DISTINCT FROM source.tenant_id
 AND {_same_as_source("definition", "entity_timeseries_property_definitions")}
 AND definition.definition_fingerprint = source.definition_fingerprint
 AND definition.property_name = :property_name
LEFT JOIN tabular_ontology_materialization_runs publication
 ON publication.id = coverage.materialization_run_id
 AND publication.mapping_id = source.mapping_id AND publication.project_id = source.project_id
 AND publication.datatable_id = source.datatable_id
 AND publication.tenant_id IS NOT DISTINCT FROM source.tenant_id
 AND {_same_as_source("publication", "tabular_ontology_materialization_runs")}
 AND publication.source_transaction_id = accepted.source_transaction_id
 AND publication.status = 'completed'
LEFT JOIN LATERAL (
 SELECT jsonb_agg(jsonb_build_object(
   'property', d.property_name, 'timestamp_column', d.timestamp_column,
   'value_column', d.value_column, 'value_type', d.value_type, 'shadow', d.shadow)) AS properties
 FROM entity_timeseries_property_definitions d
 WHERE accepted.repair_plan IS NOT NULL AND d.mapping_id = source.mapping_id
 AND d.project_id = source.project_id AND d.tenant_id IS NOT DISTINCT FROM source.tenant_id
 AND {_same_as_source("d", "entity_timeseries_property_definitions")}
 AND d.definition_fingerprint = source.definition_fingerprint
) published ON true
WHERE """
    + _SCOPE
    + f"""
AND EXISTS (SELECT 1 FROM jsonb_array_elements(m.mapping_config->'time_series_properties') p
            WHERE btrim(p->>'property', :name_whitespace) = :property_name)
AND (:deduplicate = false OR NOT EXISTS (
 SELECT 1 FROM ontology_property_provenance physical
 WHERE physical.entity_id = source.entity_id AND physical.mapping_id = source.mapping_id
 AND physical.source_kind = 'datatable' AND physical.source_id = source.datatable_id
 AND physical.property_name = :property_name AND physical.target_kind = 'entity_property'
 AND physical.source_transaction_id = accepted.source_transaction_id
 AND physical.materialization_run_id = accepted.id
 AND physical.source_locator = jsonb_build_object(
     'identity', source.identity_filter,
     'columns', CASE WHEN definition.value_column = definition.timestamp_column
        THEN jsonb_build_array(definition.value_column)
        ELSE jsonb_build_array(definition.value_column, definition.timestamp_column) END,
     'transaction_id', accepted.source_transaction_id::text)
 AND physical.project_id = source.project_id
 AND physical.tenant_id IS NOT DISTINCT FROM source.tenant_id
 AND {_same_as_source("physical", "ontology_property_provenance")}
))
"""
    + _CURSOR
)


def source_pages(session: Session, params: dict[str, Any]) -> list[dict[str, Any]]:
    """At most two bounded pages; callers merge them with the physical page."""
    params = {
        "source_ref_id": None,
        "deduplicate": True,
        "name_whitespace": NAME_WHITESPACE,
        **params,
    }
    result = []
    for kind, query in (("row", _SCALAR), ("series", _SERIES)):
        for row in session.execute(text(query), params).mappings():
            result.append({**dict(row), "kind": kind})
    return result
