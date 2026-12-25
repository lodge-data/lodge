"""Migration 0814 drops the schema reference columns and keeps every schema row."""

from __future__ import annotations

import importlib
import uuid
from collections.abc import Iterator

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.engine import Engine

pytestmark = pytest.mark.integration

MIGRATION = importlib.import_module(
    "backend.migrations.versions.0814_drop_schema_reference_columns"
)
COLUMNS = {"referenced_entity_type_ids", "referenced_relationship_type_ids"}


@pytest.fixture
def schema_before(owner_engine: Engine) -> Iterator[tuple[sa.Connection, str]]:
    """``ontology_schemas`` as 0813 left it, holding one schema with references."""

    schema = f"schema_refs_0814_{uuid.uuid4().hex}"
    with owner_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        connection.execute(sa.text(f'CREATE SCHEMA "{schema}"'))
        connection.execute(sa.text(f'SET search_path TO "{schema}"'))
        connection.execute(
            sa.text(
                "CREATE TABLE ontology_schemas (id uuid PRIMARY KEY, name text NOT NULL, "
                "referenced_entity_type_ids jsonb NOT NULL DEFAULT '[]'::jsonb, "
                "referenced_relationship_type_ids jsonb NOT NULL DEFAULT '[]'::jsonb)"
            )
        )
        connection.execute(
            sa.text(
                "INSERT INTO ontology_schemas VALUES "
                "(:id, 'Library', '[\"a\"]'::jsonb, '[\"b\"]'::jsonb)"
            ),
            {"id": uuid.uuid4()},
        )
        try:
            yield connection, schema
        finally:
            connection.execute(sa.text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))


def _columns(connection: sa.Connection, schema: str) -> set[str]:
    rows = connection.execute(
        sa.text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = :schema AND table_name = 'ontology_schemas'"
        ),
        {"schema": schema},
    )
    return {row[0] for row in rows}


def test_upgrade_drops_the_columns_and_downgrade_restores_them(
    schema_before: tuple[sa.Connection, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    connection, schema = schema_before
    monkeypatch.setattr(MIGRATION, "op", Operations(MigrationContext.configure(connection)))

    MIGRATION.upgrade()
    assert _columns(connection, schema) == {"id", "name"}
    assert connection.execute(sa.text("SELECT name FROM ontology_schemas")).scalars().all() == [
        "Library"
    ]

    MIGRATION.downgrade()
    assert COLUMNS <= _columns(connection, schema)
    restored = connection.execute(
        sa.text(
            "SELECT referenced_entity_type_ids, referenced_relationship_type_ids "
            "FROM ontology_schemas"
        )
    ).one()
    assert tuple(restored) == ([], [])

    MIGRATION.upgrade()
    assert _columns(connection, schema) == {"id", "name"}
