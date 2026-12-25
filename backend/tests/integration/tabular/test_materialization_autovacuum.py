"""Exercise the maintenance migration against PostgreSQL's actual catalog."""

import importlib
import uuid

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from backend.tests.support.owner_privileges import schema_owner

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    ("migration_name", "tables"),
    [
        (
            "0553_materialization_sidecar_autovacuum",
            (
                "entity_identifier_claims",
                "entity_search_terms",
                "entity_timeseries_source_refs",
                "entity_timeseries_property_refs",
                "entity_timeseries_cache",
                "entity_timeseries_observations",
            ),
        ),
        ("0554_entity_embedding_autovacuum", ("entity_embeddings",)),
    ],
)
def test_sidecar_maintenance_preserves_rows_and_unrelated_options(
    db_session, migration_name, tables
):
    migration = importlib.import_module(f"backend.migrations.versions.{migration_name}")
    connection = db_session.connection()
    # The whole test builds and migrates a private schema: owner work.
    with schema_owner(connection):
        schema = f"vacuum_test_{uuid.uuid4().hex}"
        connection.execute(sa.text(f"CREATE SCHEMA {schema}"))
        connection.execute(sa.text(f"SET LOCAL search_path TO {schema}"))
        for table in (*tables, "unrelated"):
            connection.execute(
                sa.text(f"CREATE TABLE {table} (id int, value jsonb) WITH (fillfactor=80)")
            )
            connection.execute(
                sa.text(f"INSERT INTO {table} VALUES (1, :value), (2, :value)"),
                {"value": '{"history": [1, 2, 3], "label": "unchanged"}'},
            )

        def options(table):
            values = connection.execute(
                sa.text("SELECT reloptions FROM pg_class WHERE oid=to_regclass(:table)"),
                {"table": table},
            ).scalar_one()
            return dict(value.split("=", 1) for value in values)

        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            migration.upgrade()  # Safe when production settings were applied first.
            for table in tables:
                actual = options(table)
                assert actual["fillfactor"] == "80"
                # Verify PostgreSQL's effective thresholds at a five-million-row size.
                assert (
                    float(actual["autovacuum_vacuum_scale_factor"]) * 5_000_000
                    + int(actual["autovacuum_vacuum_threshold"])
                ) == 101_000
                assert (
                    float(actual["autovacuum_analyze_scale_factor"]) * 5_000_000
                    + int(actual["autovacuum_analyze_threshold"])
                ) == 51_000
                assert (
                    float(actual["autovacuum_vacuum_insert_scale_factor"]) * 5_000_000
                    + int(actual["autovacuum_vacuum_insert_threshold"])
                ) == 251_000
            assert options("unrelated") == {"fillfactor": "80"}
            migration.downgrade()

        for table in (*tables, "unrelated"):
            assert options(table) == {"fillfactor": "80"}
            rows = connection.execute(sa.text(f"SELECT id, value FROM {table} ORDER BY id"))
            assert rows.all() == [
                (1, {"history": [1, 2, 3], "label": "unchanged"}),
                (2, {"history": [1, 2, 3], "label": "unchanged"}),
            ]
