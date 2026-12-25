"""Set-based SQL for normalized time-series source persistence."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.sql.elements import TextClause

from backend.core.ontology.branch_visibility import same_scope_sql
from backend.modules.ontology.tabular_mapping.materialization.affected_scope import AffectedRowScope


def time_series_definition_insert_statement() -> TextClause:
    """Publish the small immutable property-definition set for one run."""

    return text(
        "INSERT INTO entity_timeseries_property_definitions ("
        "id, created_at, updated_at, tenant_id, project_id, project_branch_id, mapping_id, "
        "definition_fingerprint, property_name, timestamp_column, value_column, value_type, "
        "shadow) "
        "SELECT gen_random_uuid(), now(), now(), :tenant_id, :project_id, :project_branch_id, "
        ":mapping_id, :definition_fingerprint, property_name, timestamp_column, value_column, "
        "value_type, shadow FROM _ts_ref_properties "
        "ON CONFLICT (mapping_id, project_branch_id, definition_fingerprint, property_name) "
        "DO NOTHING"
    )


def time_series_source_ref_finalize_statement() -> TextClause:
    """Upsert buckets and return candidate/affected counts from one CTE."""

    return text(
        "WITH active_entities AS MATERIALIZED ("
        "SELECT DISTINCT ON (r.entity_id, r.identity_filter_key) r.entity_id, "
        "r.identity_filter_key, r.identity_filter FROM tabular_materialization_run_entities AS r "
        "WHERE r.run_id = :run_id AND r.generation = :scratch_generation "
        "AND r.identity_filter_key IS NOT NULL AND r.identity_filter IS NOT NULL "
        "ORDER BY r.entity_id, r.identity_filter_key, r.ordinal), "
        "write AS (INSERT INTO entity_timeseries_source_refs AS target ("
        "id, created_at, updated_at, tenant_id, project_id, project_branch_id, entity_id, "
        "mapping_id, datatable_id, definition_fingerprint, "
        "identity_filter_key, identity_filter) "
        "SELECT gen_random_uuid(), now(), now(), :tenant_id, :project_id, :project_branch_id, "
        "a.entity_id, :mapping_id, :datatable_id, :definition_fingerprint, "
        "a.identity_filter_key, a.identity_filter FROM active_entities AS a "
        "ON CONFLICT (entity_id, mapping_id, project_branch_id, identity_filter_key) DO UPDATE SET "
        "updated_at = now(), "
        "datatable_id = EXCLUDED.datatable_id, "
        "definition_fingerprint = EXCLUDED.definition_fingerprint, "
        "identity_filter = EXCLUDED.identity_filter "
        "WHERE target.datatable_id IS DISTINCT FROM EXCLUDED.datatable_id "
        "OR target.definition_fingerprint IS DISTINCT FROM EXCLUDED.definition_fingerprint "
        "OR target.identity_filter IS DISTINCT FROM EXCLUDED.identity_filter RETURNING 1) "
        "SELECT (SELECT count(*) FROM active_entities) AS candidate_count, "
        "(SELECT count(*) FROM write) AS affected_count"
    )


def time_series_source_ref_stale_delete_statement(
    *, affected_scope: AffectedRowScope | None = None
) -> TextClause:
    """Delete only source buckets absent from the completed run ledger."""

    affected_filter = ""
    if affected_scope is not None:
        affected_filter = (
            " AND EXISTS (SELECT 1 FROM tabular_materialization_run_keys captured"
            " WHERE captured.run_id=:affected_run_id AND captured.generation=:affected_generation"
            " AND captured.kind='affected_source_ref_id' AND captured.key=target.id::text)"
        )
    return text(
        "DELETE FROM entity_timeseries_source_refs AS target WHERE target.mapping_id = :mapping_id "
        "AND target.project_id = :project_id "
        "AND target.tenant_id IS NOT DISTINCT FROM :tenant_id "
        "AND "
        + same_scope_sql(
            "target.project_branch_id",
            ":project_branch_id",
            left_table="entity_timeseries_source_refs",
        )
        + " "
        + affected_filter
        + " AND NOT EXISTS (SELECT 1 FROM tabular_materialization_run_entities AS active "
        "WHERE active.run_id = :run_id AND active.generation = :scratch_generation "
        "AND active.entity_id = target.entity_id "
        "AND active.identity_filter_key = target.identity_filter_key)"
    )


def time_series_source_ref_coverage_statement() -> TextClause:
    """Publish the complete marker after source upsert and stale cleanup."""

    return text(
        "INSERT INTO entity_timeseries_source_ref_coverage ("
        "id, created_at, updated_at, tenant_id, project_id, project_branch_id, mapping_id, "
        "materialization_run_id, definition_fingerprint, source_count, definition_count) "
        "VALUES (gen_random_uuid(), now(), now(), :tenant_id, :project_id, :project_branch_id, "
        ":mapping_id, :run_id, :definition_fingerprint, :source_count, :definition_count) "
        "ON CONFLICT (mapping_id, project_branch_id) DO UPDATE SET updated_at = now(), "
        "materialization_run_id = EXCLUDED.materialization_run_id, "
        "definition_fingerprint = EXCLUDED.definition_fingerprint, "
        "source_count = EXCLUDED.source_count, "
        "definition_count = EXCLUDED.definition_count"
    )


def time_series_definition_gc_statement() -> TextClause:
    """Remove superseded immutable definitions after coverage is active."""

    return text(
        "DELETE FROM entity_timeseries_property_definitions AS definition "
        "WHERE definition.mapping_id = :mapping_id "
        "AND definition.project_id = :project_id "
        "AND "
        + same_scope_sql(
            "definition.project_branch_id",
            ":project_branch_id",
            left_table="entity_timeseries_property_definitions",
        )
        + " "
        "AND definition.tenant_id IS NOT DISTINCT FROM :tenant_id "
        "AND definition.definition_fingerprint <> :definition_fingerprint"
    )


__all__ = [
    "time_series_definition_insert_statement",
    "time_series_definition_gc_statement",
    "time_series_source_ref_coverage_statement",
    "time_series_source_ref_finalize_statement",
    "time_series_source_ref_stale_delete_statement",
]
