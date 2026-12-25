"""Exercise the chunk and exact-observation migration against PostgreSQL."""

import importlib
import uuid

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.engine import Engine


def test_upgrade_preserves_bundles_and_widens_observation_identity(
    owner_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    migration = importlib.import_module(
        "backend.migrations.versions.0537_chunked_relationship_bundles"
    )
    schema = f"relationship_chunk_migration_{uuid.uuid4().hex}"
    with owner_engine.connect() as connection:
        transaction = connection.begin()
        try:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            connection.execute(text(f'SET LOCAL search_path TO "{schema}"'))
            connection.execute(
                text(
                    "CREATE TABLE tabular_relationship_bundles ("
                    "branch_scope_id uuid NOT NULL, bundle_id uuid NOT NULL, "
                    "mapping_id uuid NOT NULL, row_key text NOT NULL, "
                    "PRIMARY KEY (branch_scope_id, bundle_id), "
                    "CONSTRAINT uq_tabular_relationship_bundle_source_row "
                    "UNIQUE (branch_scope_id, mapping_id, row_key))"
                )
            )
            connection.execute(
                text(
                    "CREATE TABLE tabular_materialization_run_relationship_observations ("
                    "run_id uuid NOT NULL, generation uuid NOT NULL, mapping_id uuid NOT NULL, "
                    "row_key text NOT NULL, relationship_id uuid NOT NULL, "
                    "target_entity_id uuid NOT NULL, evidence_id uuid NOT NULL, "
                    "mapping_ordinal smallint NOT NULL, "
                    "PRIMARY KEY (run_id, generation, mapping_id, row_key, relationship_id))"
                )
            )
            bundle = {
                "scope": uuid.uuid4(),
                "bundle": uuid.uuid4(),
                "mapping": uuid.uuid4(),
                "row": "source-row",
            }
            connection.execute(
                text(
                    "INSERT INTO tabular_relationship_bundles "
                    "(branch_scope_id, bundle_id, mapping_id, row_key) "
                    "VALUES (:scope, :bundle, :mapping, :row)"
                ),
                bundle,
            )
            monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))
            monkeypatch.setattr(
                migration,
                "_RELATIONSHIP_EDGES_VIEW_SQL",
                "CREATE OR REPLACE VIEW ontology_relationship_edges AS SELECT 1 AS id",
            )

            migration.upgrade()

            assert connection.execute(
                text(
                    "SELECT bundle_id, chunk_ordinal FROM tabular_relationship_bundles "
                    "WHERE branch_scope_id=:scope"
                ),
                bundle,
            ).one() == (bundle["bundle"], 0)
            connection.execute(
                text(
                    "INSERT INTO tabular_relationship_bundles "
                    "(branch_scope_id, bundle_id, mapping_id, row_key, chunk_ordinal) "
                    "VALUES (:scope, :second_bundle, :mapping, :row, 1)"
                ),
                {**bundle, "second_bundle": uuid.uuid4()},
            )
            observation = {
                "run": uuid.uuid4(),
                "generation": uuid.uuid4(),
                "mapping": bundle["mapping"],
                "row": bundle["row"],
                "relationship": uuid.uuid4(),
                "target": uuid.uuid4(),
                "first_evidence": uuid.uuid4(),
                "second_evidence": uuid.uuid4(),
            }
            connection.execute(
                text(
                    "INSERT INTO tabular_materialization_run_relationship_observations VALUES "
                    "(:run, :generation, :mapping, :row, :relationship, :target, "
                    ":first_evidence, 0), "
                    "(:run, :generation, :mapping, :row, :relationship, :target, "
                    ":second_evidence, 0)"
                ),
                observation,
            )
            assert (
                connection.scalar(
                    text(
                        "SELECT count(*) FROM tabular_materialization_run_relationship_observations"
                    )
                )
                == 2
            )
            with pytest.raises(RuntimeError, match="cannot be downgraded"):
                migration.downgrade()
        finally:
            transaction.rollback()
