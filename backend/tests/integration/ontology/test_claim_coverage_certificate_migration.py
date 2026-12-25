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

MIGRATION = importlib.import_module(
    "backend.migrations.versions.0507_resolution_claim_coverage_certificates"
)


def test_claim_coverage_generation_triggers_are_statement_bounded_and_exact(
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    schema = f"claim_coverage_{uuid.uuid4().hex[:12]}"
    engine = create_engine(
        make_url(database_url.replace("+asyncpg", "")),
        poolclass=NullPool,
    )
    project_id = uuid.uuid4()
    branch_id = uuid.uuid4()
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
                    CREATE TABLE entity_identifier_claims
                      (id uuid PRIMARY KEY, project_id uuid);
                    CREATE TABLE ontology_entity_contributions
                      (id uuid PRIMARY KEY, project_id uuid);
                    CREATE TABLE tabular_ontology_mappings
                      (id uuid PRIMARY KEY, project_id uuid);
                    CREATE TABLE ontology_projection_runs (
                      id uuid PRIMARY KEY,
                      project_id uuid,
                      project_branch_id uuid,
                      metadata_json jsonb NOT NULL DEFAULT '{}'::jsonb
                    );
                    CREATE TABLE project_branch_changes
                      (id uuid PRIMARY KEY, project_id uuid);
                    """
                )
            )
            monkeypatch.setattr(
                MIGRATION,
                "op",
                Operations(MigrationContext.configure(connection)),
            )
            MIGRATION.upgrade()
            connection.execute(
                text("INSERT INTO projects (id) VALUES (:project_id)"),
                {"project_id": project_id},
            )
            connection.execute(
                text("INSERT INTO project_branches (id) VALUES (:branch_id)"),
                {"branch_id": branch_id},
            )
            connection.execute(
                text(
                    """
                    INSERT INTO entities (id, project_id)
                    SELECT gen_random_uuid(), :project_id
                    FROM generate_series(1, 10)
                    """
                ),
                {"project_id": project_id},
            )
            assert _generation(connection, project_id) == 1

            connection.execute(
                text("UPDATE entities SET id = id WHERE project_id = :project_id"),
                {"project_id": project_id},
            )
            assert _generation(connection, project_id) == 2

            projection_id = uuid.uuid4()
            connection.execute(
                text(
                    """
                    INSERT INTO ontology_projection_runs (id, project_id)
                    VALUES (:projection_id, :project_id)
                    """
                ),
                {"projection_id": projection_id, "project_id": project_id},
            )
            assert _generation(connection, project_id) == 3

            connection.execute(
                text(
                    """
                    UPDATE ontology_projection_runs
                    SET metadata_json = '{"status": "complete"}'::jsonb
                    WHERE id = :projection_id
                    """
                ),
                {"projection_id": projection_id},
            )
            assert _generation(connection, project_id) == 3

            connection.execute(
                text(
                    """
                    UPDATE ontology_projection_runs
                    SET project_branch_id = :branch_id
                    WHERE id = :projection_id
                    """
                ),
                {"projection_id": projection_id, "branch_id": branch_id},
            )
            assert _generation(connection, project_id) == 4

            connection.execute(
                text("DELETE FROM ontology_projection_runs WHERE id = :projection_id"),
                {"projection_id": projection_id},
            )
            assert _generation(connection, project_id) == 5
    finally:
        with engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        engine.dispose()


def _generation(connection, project_id: uuid.UUID) -> int:
    return int(
        connection.execute(
            text(
                """
                SELECT generation
                FROM entity_resolution_claim_coverage_generations
                WHERE project_id = :project_id
                """
            ),
            {"project_id": project_id},
        ).scalar_one()
    )
