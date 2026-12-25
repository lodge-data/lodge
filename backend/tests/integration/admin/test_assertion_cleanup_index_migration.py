"""Real PostgreSQL coverage for mapping-driven assertion cleanup indexes."""

from __future__ import annotations

import importlib
import uuid

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.engine import Engine


@pytest.mark.integration
def test_assertion_cleanup_indexes_upgrade_retry_and_downgrade(
    owner_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migration = importlib.import_module(
        "backend.migrations.versions.0536_mapping_driven_assertion_cleanup"
    )
    schema = f"assertion_cleanup_index_{uuid.uuid4().hex}"
    with owner_engine.connect() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        connection.execute(text(f'SET search_path TO "{schema}"'))
        connection.commit()
        try:
            _exercise_migration(connection, migration, monkeypatch)
        finally:
            connection.rollback()
            connection.execute(text("RESET search_path"))
            connection.commit()
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            connection.commit()


def _exercise_migration(connection, migration, monkeypatch: pytest.MonkeyPatch) -> None:
    connection.execute(
        text(
            "CREATE TABLE entity_tabular_contributions ("
            "id uuid, tenant_id uuid, mapping_id uuid, row_key text, "
            "project_id uuid, project_branch_id uuid)"
        )
    )
    connection.execute(
        text(
            "CREATE INDEX ix_entity_tabular_contrib_row "
            "ON entity_tabular_contributions (tenant_id, mapping_id, row_key)"
        )
    )
    connection.execute(
        text(
            "CREATE TABLE tabular_relationship_assertions ("
            "entity_tabular_contribution_id uuid, assertion_id uuid, "
            "branch_scope_id uuid, relationship_id uuid, project_branch_id uuid)"
        )
    )
    connection.execute(
        text(
            "CREATE INDEX ix_tabular_rel_assertion_entity_contribution "
            "ON tabular_relationship_assertions (entity_tabular_contribution_id)"
        )
    )
    connection.commit()
    context = MigrationContext.configure(connection)
    monkeypatch.setattr(migration, "op", Operations(context))

    replace_index = migration.replace_index_concurrently
    replacement_calls = 0

    def fail_second_replacement(*args, **kwargs) -> None:
        nonlocal replacement_calls
        replacement_calls += 1
        if replacement_calls == 2:
            raise RuntimeError("interrupted after first replacement")
        replace_index(*args, **kwargs)

    monkeypatch.setattr(migration, "replace_index_concurrently", fail_second_replacement)
    with pytest.raises(RuntimeError, match="interrupted after first replacement"):
        with context.begin_transaction():
            migration.upgrade()
    first_build_oid = _oid(connection, "ix_entity_tabular_contrib_row_cursor_build")
    assert first_build_oid is not None

    monkeypatch.setattr(migration, "replace_index_concurrently", replace_index)
    with context.begin_transaction():
        migration.upgrade()
    upgraded = _definitions(connection)
    upgraded_oids = _oids(connection)
    assert upgraded_oids["ix_entity_tabular_contrib_row"] == first_build_oid
    with context.begin_transaction():
        migration.upgrade()
    assert _definitions(connection) == upgraded
    assert _oids(connection) == upgraded_oids

    with context.begin_transaction():
        migration.downgrade()
    downgraded = _definitions(connection, expect_upgraded=False)
    assert "row_key)" in downgraded["ix_entity_tabular_contrib_row"]
    assert "row_key, id)" not in downgraded["ix_entity_tabular_contrib_row"]
    assert (
        "entity_tabular_contribution_id)"
        in downgraded["ix_tabular_rel_assertion_entity_contribution"]
    )


def _definitions(connection, *, expect_upgraded: bool = True) -> dict[str, str]:
    names = (
        "ix_entity_tabular_contrib_row",
        "ix_tabular_rel_assertion_entity_contribution",
    )
    definitions = {
        name: connection.execute(
            text("SELECT pg_get_indexdef(to_regclass(:name))"), {"name": name}
        ).scalar_one()
        for name in names
    }
    if expect_upgraded:
        assert "row_key, id) INCLUDE (project_id, project_branch_id)" in definitions[names[0]]
        assert (
            "entity_tabular_contribution_id, assertion_id) "
            "INCLUDE (branch_scope_id, relationship_id, project_branch_id)" in definitions[names[1]]
        )
    return definitions


def _oids(connection) -> dict[str, int]:
    return {
        name: connection.execute(
            text("SELECT to_regclass(:name)::oid"), {"name": name}
        ).scalar_one()
        for name in (
            "ix_entity_tabular_contrib_row",
            "ix_tabular_rel_assertion_entity_contribution",
        )
    }


def _oid(connection, name: str) -> int | None:
    return connection.execute(text("SELECT to_regclass(:name)::oid"), {"name": name}).scalar_one()
