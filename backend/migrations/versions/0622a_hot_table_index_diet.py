"""Drop seven indexes that every materialization write pays for and no read needs.

Each row a tabular materialization writes into these tables adds one entry to
each of their indexes. These seven answer nothing another index does not
answer with the same plan shape:

- ``ix_entity_relationships_project_id`` (project_id) and
  ``ix_entity_relationships_project_tenant`` (project_id, tenant_id): key
  prefixes of ``ix_entity_relationships_project_tenant_updated``, which is the
  same size and answers project counts, audits and the ``projects`` FK
  cascade with the same index scan.
- ``ix_entity_relationships_tenant_id`` (tenant_id): no query reads
  relationships by tenant alone (every tenant predicate rides with a
  project), and ``tenant_id`` has no foreign key to enforce.
- ``ix_entity_tabular_contrib_datatable`` (datatable_id): a key prefix of
  ``ix_entity_tabular_contrib_latest_row``, which also serves the
  ``data_tables`` FK cascade.
- ``ix_entity_tabular_contributions_materialization_run_id``: a key prefix of
  ``ix_entity_tabular_contrib_materialization_entity`` (0502), which serves
  the run FK cascade.
- ``ix_entity_ts_refs_mapping`` (mapping_id): a key prefix of
  ``ix_entity_ts_refs_mapping_branch_property_id``.
- ``ix_tabular_relationship_bundle_projection`` (projection_run_id): the
  column has no foreign key and no query filters on it.

``EXPLAIN ANALYZE`` of every read, delete and FK cascade that could use them,
on a 390k-entity fixture, kept the same plan shape after the drop; the
evidence is in the PR.

Dropped CONCURRENTLY with short lock waits, retried: materialization
transactions hold these tables for a minute or more, and a long wait for the
drop's lock would queue new plans behind it. The downgrade rebuilds each
concurrently.

Revision ID: 0622a
Revises: 0622
"""

from __future__ import annotations

from alembic import op

from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0622a"
down_revision = "0622"
branch_labels = None
depends_on = None

#: (index, table, columns). Plain, non-unique, non-partial btrees.
_DROPPED: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("ix_entity_relationships_project_id", "entity_relationships", ("project_id",)),
    (
        "ix_entity_relationships_project_tenant",
        "entity_relationships",
        ("project_id", "tenant_id"),
    ),
    ("ix_entity_relationships_tenant_id", "entity_relationships", ("tenant_id",)),
    ("ix_entity_tabular_contrib_datatable", "entity_tabular_contributions", ("datatable_id",)),
    (
        "ix_entity_tabular_contributions_materialization_run_id",
        "entity_tabular_contributions",
        ("materialization_run_id",),
    ),
    ("ix_entity_ts_refs_mapping", "entity_timeseries_property_refs", ("mapping_id",)),
    (
        "ix_tabular_relationship_bundle_projection",
        "tabular_relationship_bundles",
        ("projection_run_id",),
    ),
)

#: Each drop waits at most 5 s for its lock; retry for about ten minutes so a
#: deploy outlasts a running materialization instead of failing on it.
_DROP_ATTEMPTS = 120


def upgrade() -> None:
    for index_name, _table, _columns in _DROPPED:
        drop_index_concurrently(op, index_name, attempts=_DROP_ATTEMPTS)


def downgrade() -> None:
    for index_name, table, columns in _DROPPED:
        ensure_index_concurrently(
            op,
            index_name=index_name,
            table_name=table,
            columns=list(columns),
            expected_fragments=(f".{table} using btree ({', '.join(columns)})",),
            unexpected_fragments=("unique index", " where ", " include "),
            build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
        )
