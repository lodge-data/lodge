"""Frozen summary input trigger inventory for migration 0788."""

from backend.migrations.read_version_triggers import DIRECT, ROWS, VersionedTable

# The packed caches name a mapping and entity rather than a project. Resolve
# either parent, including during a cascading delete of the other parent.
_VIA_PARENTS = f"""SELECT mapping.project_id FROM
    (SELECT DISTINCT mapping_id FROM {ROWS}) changed
    JOIN tabular_ontology_mappings mapping ON mapping.id = changed.mapping_id
    UNION SELECT entity.project_id FROM
    (SELECT DISTINCT entity_id FROM {ROWS}) changed
    JOIN entities entity ON entity.id = changed.entity_id"""

SUMMARY_INPUT_TABLES = (
    VersionedTable("entity_timeseries_cache", _VIA_PARENTS),
    VersionedTable("entity_timeseries_source_cache", _VIA_PARENTS),
    VersionedTable("entity_timeseries_source_refs", DIRECT),
    VersionedTable("entity_timeseries_property_definitions", DIRECT),
    VersionedTable("entity_timeseries_observations", DIRECT),
    VersionedTable("entity_restricted_properties", DIRECT),
)
