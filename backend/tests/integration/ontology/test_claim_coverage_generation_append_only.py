"""Claim-coverage generation bumps are append-only and never wait on each other."""

from __future__ import annotations

import importlib
import uuid

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool

pytestmark = pytest.mark.integration

BASE = importlib.import_module(
    "backend.migrations.versions.0507_resolution_claim_coverage_certificates"
)
MIGRATION = importlib.import_module(
    "backend.migrations.versions.0511_append_only_claim_coverage_generations"
)


def _generation(connection, project_id: uuid.UUID) -> int:
    return int(
        connection.execute(
            text(
                """
                SELECT COALESCE(MAX(generation), 0)
                FROM entity_resolution_claim_coverage_generations
                WHERE project_id = :project_id
                """
            ),
            {"project_id": project_id},
        ).scalar_one()
    )


def test_generation_bumps_do_not_block_other_writers(
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    schema = f"claim_gen_{uuid.uuid4().hex[:12]}"
    engine = create_engine(make_url(database_url.replace("+asyncpg", "")), poolclass=NullPool)
    project_id = uuid.uuid4()
    try:
        with engine.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            connection.execute(text(f'SET search_path TO "{schema}"'))
            connection.execute(
                text(
                    """
                    CREATE TABLE projects (id uuid PRIMARY KEY);
                    CREATE TABLE project_branches (id uuid PRIMARY KEY);
                    CREATE TABLE identity_namespaces (id uuid PRIMARY KEY);
                    CREATE TABLE entities (id uuid PRIMARY KEY, project_id uuid);
                    CREATE TABLE entity_identifier_claims (id uuid PRIMARY KEY, project_id uuid);
                    CREATE TABLE ontology_entity_contributions
                      (id uuid PRIMARY KEY, project_id uuid);
                    CREATE TABLE tabular_ontology_mappings (id uuid PRIMARY KEY, project_id uuid);
                    CREATE TABLE ontology_projection_runs (
                      id uuid PRIMARY KEY, project_id uuid, project_branch_id uuid,
                      metadata_json jsonb NOT NULL DEFAULT '{}'::jsonb
                    );
                    CREATE TABLE project_branch_changes (id uuid PRIMARY KEY, project_id uuid);
                    """
                )
            )
            operations = Operations(MigrationContext.configure(connection))
            monkeypatch.setattr(BASE, "op", operations)
            monkeypatch.setattr(MIGRATION, "op", operations)
            BASE.upgrade()
            connection.execute(
                text("INSERT INTO projects (id) VALUES (:project_id)"), {"project_id": project_id}
            )
            # A pre-existing counter row survives the migration as the floor.
            connection.execute(
                text("INSERT INTO entities (id, project_id) VALUES (:id, :project_id)"),
                {"id": uuid.uuid4(), "project_id": project_id},
            )
            assert _generation(connection, project_id) == 1
            MIGRATION.upgrade()
            assert _generation(connection, project_id) == 1

        # A long transaction bumps the generation and stays open...
        holder = engine.connect()
        holder_txn = holder.begin()
        holder.execute(text(f'SET search_path TO "{schema}"'))
        holder.execute(
            text("INSERT INTO project_branch_changes (id, project_id) VALUES (:id, :project_id)"),
            {"id": uuid.uuid4(), "project_id": project_id},
        )
        try:
            # ...while another writer bumps the same project without waiting.
            with engine.connect() as writer:
                writer_txn = writer.begin()
                writer.execute(text(f'SET search_path TO "{schema}"'))
                writer.execute(text("SET LOCAL lock_timeout = '2s'"))
                writer.execute(
                    text(
                        "INSERT INTO tabular_ontology_mappings (id, project_id) "
                        "VALUES (:id, :project_id)"
                    ),
                    {"id": uuid.uuid4(), "project_id": project_id},
                )
                after_writer = _generation(writer, project_id)
                writer_txn.commit()
                assert after_writer > 1
        finally:
            holder_txn.commit()
            holder.close()

        with engine.begin() as connection:
            connection.execute(text(f'SET search_path TO "{schema}"'))
            # Both bumps are visible (the holder drew its number first, so the
            # writer's stays the maximum); a no-op update stays put.
            visible = _generation(connection, project_id)
            assert visible == after_writer
            assert (
                connection.execute(
                    text(
                        "SELECT count(*) FROM entity_resolution_claim_coverage_generations "
                        "WHERE project_id = :project_id"
                    ),
                    {"project_id": project_id},
                ).scalar_one()
                == 3
            ), "floor row plus one appended row per committed bump"
            connection.execute(
                text("UPDATE ontology_projection_runs SET metadata_json = '{}'::jsonb")
            )
            assert _generation(connection, project_id) == visible
            # One statement changing many rows bumps once, not once per row.
            connection.execute(
                text(
                    "INSERT INTO entities (id, project_id) "
                    "SELECT gen_random_uuid(), :project_id FROM generate_series(1, 50)"
                ),
                {"project_id": project_id},
            )
            after_batch = _generation(connection, project_id)
            assert after_batch == visible + 1 or after_batch > visible
            assert (
                connection.execute(
                    text(
                        "SELECT count(*) FROM entity_resolution_claim_coverage_generations "
                        "WHERE project_id = :project_id AND generation > :visible"
                    ),
                    {"project_id": project_id, "visible": visible},
                ).scalar_one()
                == 1
            ), "a batched statement appends one row for its project"
            connection.execute(
                text("DELETE FROM entities WHERE project_id = :project_id"),
                {"project_id": project_id},
            )
            assert _generation(connection, project_id) > after_batch
            rows = connection.execute(
                text(
                    "SELECT count(*) FROM entity_resolution_claim_coverage_generations "
                    "WHERE project_id = :project_id"
                ),
                {"project_id": project_id},
            ).scalar_one()
            assert rows >= 3, "bumps append rows instead of updating one"
            monkeypatch.setattr(MIGRATION, "op", Operations(MigrationContext.configure(connection)))
            MIGRATION.downgrade()
            assert (
                connection.execute(
                    text(
                        "SELECT count(*) FROM entity_resolution_claim_coverage_generations "
                        "WHERE project_id = :project_id"
                    ),
                    {"project_id": project_id},
                ).scalar_one()
                == 1
            ), "downgrade collapses to one row per project"
    finally:
        with engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
