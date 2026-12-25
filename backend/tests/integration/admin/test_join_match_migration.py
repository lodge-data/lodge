"""Execute durable join scratch DDL and its storage contract in PostgreSQL."""

import importlib
import uuid

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.engine import Engine


def test_join_match_upgrade_storage_cascade_and_downgrade(
    owner_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    migration = importlib.import_module(
        "backend.migrations.versions.0534_durable_join_match_preparation"
    )
    schema = f"join_migration_{uuid.uuid4().hex}"
    with owner_engine.connect() as connection:
        transaction = connection.begin()
        try:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            connection.execute(text(f'SET LOCAL search_path TO "{schema}"'))
            connection.execute(
                text("CREATE TABLE tabular_ontology_materialization_runs (id uuid PRIMARY KEY)")
            )
            connection.execute(
                text(
                    "CREATE TABLE tabular_materialization_scratch_telemetry "
                    "(table_kind text PRIMARY KEY)"
                )
            )
            monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))
            migration.upgrade()
            persistence = dict(
                connection.execute(
                    text(
                        "SELECT relname, relpersistence FROM pg_class "
                        "WHERE relnamespace = to_regnamespace(:schema) AND relkind = 'r'"
                    ),
                    {"schema": schema},
                ).all()
            )
            assert persistence[migration._CURSORS] == "p"
            assert persistence[migration._MATCHES] == "u"
            assert (
                connection.scalar(
                    text("SELECT table_kind FROM tabular_materialization_scratch_telemetry")
                )
                == "prepared_join_matches"
            )
            values = {"run": uuid.uuid4(), "generation": uuid.uuid4()}
            connection.execute(
                text("INSERT INTO tabular_ontology_materialization_runs VALUES (:run)"), values
            )
            connection.execute(
                text(
                    f"INSERT INTO {migration._CURSORS} "
                    "(created_at, updated_at, run_id, generation, context_fingerprint) "
                    "VALUES (now(), now(), :run, :generation, 'fingerprint')"
                ),
                values,
            )
            assert (
                connection.scalar(text(f"SELECT preparation_complete FROM {migration._CURSORS}"))
                is False
            )
            connection.execute(
                text(
                    f"INSERT INTO {migration._MATCHES} VALUES "
                    "(:run, :generation, 0, 0, 0, 'identity', "
                    '\'{"id":"person"}\'::jsonb, 1700000000000001, NULL)'
                ),
                values,
            )
            assert connection.execute(
                text(f"SELECT valid_from_us, valid_to_us FROM {migration._MATCHES}")
            ).one() == (1700000000000001, None)
            connection.execute(
                text("DELETE FROM tabular_ontology_materialization_runs WHERE id = :run"), values
            )
            for table in (migration._MATCHES, migration._CURSORS):
                assert connection.scalar(text(f"SELECT count(*) FROM {table}")) == 0
            migration.downgrade()
            for table in (migration._MATCHES, migration._CURSORS):
                assert (
                    connection.scalar(text("SELECT to_regclass(:table)"), {"table": table}) is None
                )
            assert (
                connection.scalar(
                    text("SELECT count(*) FROM tabular_materialization_scratch_telemetry")
                )
                == 0
            )
        finally:
            transaction.rollback()
