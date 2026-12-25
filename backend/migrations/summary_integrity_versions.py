"""Additional inputs whose changes invalidate a cohort integrity proof."""

from backend.migrations.read_version_triggers import DIRECT, ROWS, VersionedTable

_MAPPED_TABLES = f"""SELECT DISTINCT mapping.project_id
    FROM {ROWS} changed
    JOIN tabular_ontology_mappings mapping ON mapping.datatable_id = changed.id"""

SUMMARY_INTEGRITY_TABLES = (
    VersionedTable("entity_timeseries_source_ref_coverage", DIRECT),
    VersionedTable("entity_timeseries_property_refs", DIRECT),
    VersionedTable("data_tables", _MAPPED_TABLES),
)
