"""Historical duplicate-revision migration reconciliation."""

from __future__ import annotations

import importlib
import uuid
from collections.abc import Iterator

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Engine

from backend.migrations.concurrent_indexes import ensure_index_concurrently
from backend.tests.support.historical_access import database_at_revision

pytestmark = pytest.mark.integration

_RUNTIME_TABLES = (
    "tabular_ontology_materialization_runs",
    "tabular_ontology_mapping_purge_runs",
    "project_branch_merge_runs",
)
_LIFECYCLE_COLUMNS = (
    "heartbeat_at",
    "progress_at",
    "deadline_at",
    "first_claimed_at",
    "attempt_count",
    "work_units_done",
    "work_units_total",
    "failure_kind",
    "blocked_reason",
)
_DISPATCH_COLUMNS = ("last_dispatched_at", "dispatch_expires_at", "dispatch_count")
_MIGRATION_MODULES = (
    "backend.migrations.versions.0410_materialization_run_lifecycle",
    "backend.migrations.versions.0411_mapping_purge_run_lifecycle",
    "backend.migrations.versions.0412_project_branch_run_lifecycle",
    "backend.migrations.versions.0413_run_dispatch_recovery_correctness",
)
_GEO_MODULES = (
    "backend.migrations.versions.0405_entity_geo_placement",
    "backend.migrations.versions.0406_geo_projection_space",
    "backend.migrations.versions.0407_geo_read_path_indexes",
)
_EXPECTED_INDEX_FRAGMENTS = {
    "uq_tabular_ontology_runs_active_mapping": ("stalled", "unique index"),
    "ix_tabular_ontology_materialization_runs_run_lease_active": ("stalled",),
    "ix_tabular_ontology_mapping_purge_runs_run_lease_active": ("stalled",),
    "ix_project_branch_merge_runs_run_lease_active": ("stalled", "cancelling"),
    "ix_tabular_ontology_materialization_runs_run_dispatch_active": ("queued",),
    "ix_tabular_ontology_mapping_purge_runs_run_dispatch_active": ("queued",),
    "ix_project_branch_merge_runs_run_dispatch_active": ("queued",),
}
_RECONCILED_REVISION = "0413"


@pytest.fixture(scope="module")
def migration_engine(database_url: str) -> Iterator[Engine]:
    """A database owned only by this destructive test module, at its own revision.

    Concurrent index DDL commits by definition, so neither the suite's shared
    transaction nor a savepoint can isolate these schema-shape tests. A
    dedicated database is the isolation boundary.
    """

    with database_at_revision(database_url.replace("+asyncpg", ""), _RECONCILED_REVISION) as engine:
        yield engine


def _operations(
    connection: sa.Connection, monkeypatch: pytest.MonkeyPatch
) -> tuple[MigrationContext, tuple[object, ...]]:
    context = MigrationContext.configure(connection)
    operations = Operations(context)
    for module_name in (*_MIGRATION_MODULES, *_GEO_MODULES):
        module = importlib.import_module(module_name)
        monkeypatch.setattr(module, "op", operations)
    return context, tuple(importlib.import_module(name) for name in _MIGRATION_MODULES)


def _run_reconciliation(connection: sa.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    # Alembic must own the transaction for autocommit blocks to suspend and
    # resume it around concurrent index DDL.
    connection.commit()
    context, modules = _operations(connection, monkeypatch)
    with context.begin_transaction():
        for module in modules:
            module.upgrade()


def _assert_reconciled(connection: sa.Connection) -> None:
    inspector = sa.inspect(connection)
    assert "entity_geo_positions" in inspector.get_table_names()
    assert "geo_binding" in {
        column["name"] for column in inspector.get_columns("entity_type_definitions")
    }
    assert {"geo_x", "geo_y", "geo_lod_rank"} <= {
        column["name"] for column in inspector.get_columns("network_graph_projection_nodes")
    }
    for table in _RUNTIME_TABLES:
        columns = {column["name"] for column in inspector.get_columns(table)}
        assert set(_LIFECYCLE_COLUMNS) <= columns
        assert set(_DISPATCH_COLUMNS) <= columns
    rows = connection.execute(
        sa.text(
            """
            SELECT pg_class.relname AS index_name,
                   pg_index.indisvalid,
                   lower(pg_get_indexdef(pg_index.indexrelid)) AS definition
              FROM pg_index
              JOIN pg_class ON pg_class.oid = pg_index.indexrelid
             WHERE pg_class.relname = ANY(:index_names)
            """
        ),
        {"index_names": list(_EXPECTED_INDEX_FRAGMENTS)},
    ).mappings()
    indexes = {row["index_name"]: row for row in rows}
    assert indexes.keys() == _EXPECTED_INDEX_FRAGMENTS.keys()
    for index_name, expected_fragments in _EXPECTED_INDEX_FRAGMENTS.items():
        assert indexes[index_name]["indisvalid"] is True
        assert all(fragment in indexes[index_name]["definition"] for fragment in expected_fragments)


def test_geo_only_duplicate_revision_shape_reconciles_runtime_schema(
    migration_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    with migration_engine.connect() as connection:
        for table in _RUNTIME_TABLES:
            for column in (*_DISPATCH_COLUMNS, *_LIFECYCLE_COLUMNS):
                connection.execute(
                    sa.text(f'ALTER TABLE "{table}" DROP COLUMN IF EXISTS "{column}" CASCADE')
                )
        connection.execute(sa.text("DROP INDEX IF EXISTS uq_tabular_ontology_runs_active_mapping"))
        connection.execute(
            sa.text(
                """
                CREATE UNIQUE INDEX uq_tabular_ontology_runs_active_mapping
                    ON tabular_ontology_materialization_runs
                       (mapping_id, project_branch_id) NULLS NOT DISTINCT
                 WHERE status IN ('queued', 'running')
                """
            )
        )
        connection.execute(
            sa.text(
                "DROP INDEX IF EXISTS ix_tabular_ontology_materialization_runs_run_lease_active"
            )
        )
        connection.execute(sa.text("DROP INDEX IF EXISTS ix_tabular_mat_runs_lease_expiry"))
        connection.execute(
            sa.text(
                """
                CREATE INDEX ix_tabular_mat_runs_lease_expiry
                    ON tabular_ontology_materialization_runs (lease_expires_at)
                 WHERE lease_expires_at IS NOT NULL
                """
            )
        )

        _run_reconciliation(connection, monkeypatch)
        _assert_reconciled(connection)
        # A deploy retry after an autocommit index build must remain a no-op.
        _run_reconciliation(connection, monkeypatch)
        _assert_reconciled(connection)


def test_lifecycle_only_duplicate_revision_shape_reconciles_geo_schema(
    migration_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    with migration_engine.connect() as connection:
        connection.execute(sa.text("DROP TABLE IF EXISTS entity_geo_positions CASCADE"))
        connection.execute(
            sa.text("ALTER TABLE entity_type_definitions DROP COLUMN IF EXISTS geo_binding CASCADE")
        )
        for column in ("geo_x", "geo_y", "geo_lod_rank"):
            connection.execute(
                sa.text(
                    "ALTER TABLE network_graph_projection_nodes "
                    f'DROP COLUMN IF EXISTS "{column}" CASCADE'
                )
            )
        for column in (
            "geo_placement_signature",
            "geo_placement_version",
            "geo_node_count",
            "geo_unplaceable_count",
        ):
            connection.execute(
                sa.text(
                    "ALTER TABLE network_graph_projections "
                    f'DROP COLUMN IF EXISTS "{column}" CASCADE'
                )
            )
        connection.execute(
            sa.text(
                "ALTER TABLE network_graph_projection_edges "
                "DROP COLUMN IF EXISTS evidence_class CASCADE"
            )
        )

        _run_reconciliation(connection, monkeypatch)
        _assert_reconciled(connection)


def test_invalid_concurrent_index_is_removed_and_rebuilt(migration_engine: Engine) -> None:
    suffix = uuid.uuid4().hex[:12]
    table_name = f"runtime_index_retry_{suffix}"
    index_name = f"ix_runtime_retry_{suffix}"
    try:
        with migration_engine.begin() as connection:
            connection.execute(sa.text(f'CREATE TABLE "{table_name}" (value integer NOT NULL)'))
            connection.execute(sa.text(f'INSERT INTO "{table_name}" VALUES (1), (1)'))

        with migration_engine.connect().execution_options(
            isolation_level="AUTOCOMMIT"
        ) as connection:
            with pytest.raises(sa.exc.IntegrityError):
                connection.execute(
                    sa.text(
                        f'CREATE UNIQUE INDEX CONCURRENTLY "{index_name}" ON "{table_name}" (value)'
                    )
                )

        with migration_engine.begin() as connection:
            connection.execute(
                sa.text(
                    f'DELETE FROM "{table_name}" WHERE ctid IN '
                    f'(SELECT ctid FROM "{table_name}" LIMIT 1)'
                )
            )

        with migration_engine.connect() as connection:
            context = MigrationContext.configure(connection)
            operations = Operations(context)
            with context.begin_transaction():
                ensure_index_concurrently(
                    operations,
                    index_name=index_name,
                    table_name=table_name,
                    columns=["value"],
                    expected_fragments=("unique index", "value"),
                    unique=True,
                )
            valid = connection.scalar(
                sa.text(
                    """
                    SELECT pg_index.indisvalid
                      FROM pg_index
                     WHERE pg_index.indexrelid = to_regclass(:index_name)
                    """
                ),
                {"index_name": index_name},
            )
            assert valid is True
    finally:
        with migration_engine.begin() as connection:
            connection.execute(sa.text(f'DROP TABLE IF EXISTS "{table_name}" CASCADE'))
