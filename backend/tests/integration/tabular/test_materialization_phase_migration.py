"""The phase snapshot migration preserves rows and has a reversible schema change."""

import importlib.util
import uuid
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text


def test_phase_snapshot_migration_roundtrip(owner_engine, monkeypatch):
    path = Path(__file__).parents[3] / "migrations/versions/0539_materialization_phase_progress.py"
    spec = importlib.util.spec_from_file_location("phase_migration", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    schema = f"phase_migration_{uuid.uuid4().hex}"
    with owner_engine.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        connection.execute(text(f'SET LOCAL search_path TO "{schema}"'))
        connection.execute(
            text(
                "CREATE TABLE tabular_ontology_materialization_runs "
                "(id integer PRIMARY KEY, rows_processed integer)"
            )
        )
        connection.execute(
            text("INSERT INTO tabular_ontology_materialization_runs VALUES (1,450000)")
        )
        monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))
        migration.upgrade()
        row = connection.execute(
            text(
                "SELECT rows_processed,phase_progress "
                "FROM tabular_ontology_materialization_runs WHERE id=1"
            )
        ).one()
        assert tuple(row) == (450000, {})
        connection.execute(
            text(
                "INSERT INTO tabular_ontology_materialization_runs (id,rows_processed) VALUES (2,0)"
            )
        )
        assert (
            connection.execute(
                text("SELECT phase_progress FROM tabular_ontology_materialization_runs WHERE id=2")
            ).scalar_one()
            == {}
        )
        migration.downgrade()
        assert connection.execute(
            text("SELECT rows_processed FROM tabular_ontology_materialization_runs ORDER BY id")
        ).scalars().all() == [450000, 0]
        connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
