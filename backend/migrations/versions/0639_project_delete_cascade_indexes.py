"""Index the project foreign keys a project delete cascades through.

Deleting a project runs one ``DELETE ... WHERE project_id = $1`` per
referencing table. These tables had no index leading with ``project_id``,
so each cascade step scanned the whole table (or a whole composite index):
on a large ``entity_timeseries_property_refs`` that sequential scan alone
made a project delete outlive the proxy timeout and roll back.
``project_id`` has few distinct values, so btree deduplication keeps these
indexes small.

Revision ID: 0639
Revises: 0638
"""

from alembic import op

from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0639"
down_revision = "0638"
branch_labels = None
depends_on = None

INDEXES = (
    ("ix_entity_ts_refs_project", "entity_timeseries_property_refs"),
    ("ix_ontology_property_prov_project", "ontology_property_provenance"),
    ("ix_project_branch_changes_project_id", "project_branch_changes"),
    ("ix_entity_graph_revision_memberships_project", "entity_graph_revision_memberships"),
    ("ix_entity_ts_source_refs_project", "entity_timeseries_source_refs"),
)


def upgrade():
    for index_name, table_name in INDEXES:
        ensure_index_concurrently(
            op,
            index_name=index_name,
            table_name=table_name,
            columns=["project_id"],
            build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
            expected_fragments=("using btree (project_id)",),
        )


def downgrade():
    for index_name, _table_name in reversed(INDEXES):
        drop_index_concurrently(op, index_name)
