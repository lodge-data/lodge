"""Index branch-purge cascading foreign keys missing from migrated databases.

A branch purge deletes branch-scoped parents in bulk. Unindexed referencing
columns cause one sequential child-table scan per deleted parent row. The other
indexes covered by the architecture contract already exist in migrations;
these eleven did not.

Revision ID: 0616
Revises: 0615
"""

from __future__ import annotations

from alembic import op

from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0616"
down_revision = "0615"
branch_labels = None
depends_on = None

# Child table, referencing column. Each index is built online for live data.
_MISSING_INDEXES = (
    ("data_table_identity_file_indexes", "builder_run_id"),
    ("data_table_identity_file_indexes", "file_id"),
    ("data_table_restore_runs", "restored_transaction_id"),
    ("entity_timeseries_source_ref_coverage", "materialization_run_id"),
    ("site_model_entity_geometries", "entity_id"),
    ("site_model_entity_geometries", "projection_run_id"),
    ("site_model_versions", "facility_entity_id"),
    ("spatial_frame_transforms", "child_entity_id"),
    ("spatial_frame_transforms", "parent_entity_id"),
    ("spatial_frame_transforms", "projection_run_id"),
    ("tabular_ontology_property_index_runs", "mapping_id"),
)


def upgrade() -> None:
    for table_name, column_name in _MISSING_INDEXES:
        ensure_index_concurrently(
            op,
            index_name=f"ix_{table_name}_{column_name}",
            table_name=table_name,
            columns=[column_name],
            build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
            expected_fragments=(f"using btree ({column_name})",),
        )


def downgrade() -> None:
    for table_name, column_name in reversed(_MISSING_INDEXES):
        drop_index_concurrently(op, f"ix_{table_name}_{column_name}")
