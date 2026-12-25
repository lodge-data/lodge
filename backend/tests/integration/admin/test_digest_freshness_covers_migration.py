"""0863 rebuilds the digest's freshness indexes in place with their cover columns."""

from __future__ import annotations

import importlib
import uuid

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

_TABLES = {
    "entity_relationships": "project_id uuid, tenant_id uuid, updated_at timestamptz, "
    "project_branch_id uuid",
    "entity_identifier_claims": "project_id uuid, tenant_id uuid, updated_at timestamptz, "
    "project_branch_id uuid, revoked_at timestamptz",
    "ontology_relationship_contributions": "project_id uuid, tenant_id uuid, "
    "updated_at timestamptz, project_branch_id uuid",
    "entity_tabular_contributions": "id uuid, project_id uuid, tenant_id uuid, entity_id uuid, "
    "relationship_id uuid, error text, project_branch_id uuid, updated_at timestamptz",
    "entity_resolution_decisions": "id uuid, project_id uuid, tenant_id uuid, "
    "updated_at timestamptz, project_branch_id uuid",
}

# The definitions as they stand before 0863, as created by 0367, 0543 and 0547.
_BEFORE = {
    "ix_entity_relationships_project_tenant_updated": (
        "ON entity_relationships (project_id, tenant_id, updated_at)"
    ),
    "ix_eic_graph_signature_freshness": (
        "ON entity_identifier_claims (project_id, tenant_id, updated_at) WHERE revoked_at IS NULL"
    ),
    "ix_orc_graph_signature_freshness": (
        "ON ontology_relationship_contributions (project_id, tenant_id, updated_at)"
    ),
    "ix_entity_tabular_contrib_project_tenant_audit_cover": (
        "ON entity_tabular_contributions (project_id, tenant_id) "
        "INCLUDE (entity_id, relationship_id, error, project_branch_id, updated_at)"
    ),
    "ix_entity_resolution_decision_recency": (
        "ON entity_resolution_decisions (tenant_id, project_id, updated_at, id)"
    ),
}

_AFTER_SUFFIX = {
    "ix_entity_relationships_project_tenant_updated": (
        "(project_id, tenant_id, updated_at) INCLUDE (project_branch_id)"
    ),
    "ix_eic_graph_signature_freshness": (
        "(project_id, tenant_id, updated_at) INCLUDE (project_branch_id) WHERE (revoked_at IS NULL)"
    ),
    "ix_orc_graph_signature_freshness": (
        "(project_id, tenant_id, updated_at) INCLUDE (project_branch_id)"
    ),
    "ix_entity_tabular_contrib_project_tenant_audit_cover": (
        "(project_id, tenant_id) "
        "INCLUDE (entity_id, relationship_id, error, project_branch_id, updated_at, id)"
    ),
    "ix_entity_resolution_decision_recency": (
        "(tenant_id, project_id, updated_at, id) INCLUDE (project_branch_id)"
    ),
}


@pytest.mark.integration
def test_digest_covers_upgrade_is_idempotent_and_downgrades(
    owner_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migration = importlib.import_module("backend.migrations.versions.0863_digest_freshness_covers")
    schema = f"digest_covers_{uuid.uuid4().hex}"
    with owner_engine.connect() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        connection.execute(text(f'SET search_path TO "{schema}"'))
        connection.commit()
        try:
            _exercise(connection, migration, monkeypatch)
        finally:
            connection.rollback()
            connection.execute(text("RESET search_path"))
            connection.commit()
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            connection.commit()


def _definitions(connection: Connection) -> dict[str, str]:
    rows = connection.execute(
        text("SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = current_schema()")
    ).all()
    # End the read's transaction: the migration's concurrent builds run in
    # autocommit blocks, which need the connection idle when a block opens.
    connection.commit()
    return {name: definition for name, definition in rows}


def _exercise(connection: Connection, migration, monkeypatch: pytest.MonkeyPatch) -> None:
    for table, columns in _TABLES.items():
        connection.execute(text(f"CREATE TABLE {table} ({columns})"))
    for name, body in _BEFORE.items():
        connection.execute(text(f"CREATE INDEX {name} {body}"))
    connection.commit()
    before = _definitions(connection)
    context = MigrationContext.configure(connection)
    monkeypatch.setattr(migration, "op", Operations(context))

    # A deploy interrupted partway leaves some indexes replaced; rerunning
    # finishes the rest and keeps the ones already done.
    replace_index = migration.replace_index_concurrently
    calls = 0

    def interrupt_the_third(*args, **kwargs) -> None:
        nonlocal calls
        calls += 1
        if calls == 3:
            raise RuntimeError("interrupted after two replacements")
        replace_index(*args, **kwargs)

    monkeypatch.setattr(migration, "replace_index_concurrently", interrupt_the_third)
    with pytest.raises(RuntimeError, match="interrupted after two replacements"):
        with context.begin_transaction():
            migration.upgrade()
    monkeypatch.setattr(migration, "replace_index_concurrently", replace_index)

    with context.begin_transaction():
        migration.upgrade()
    upgraded = _definitions(connection)
    assert set(upgraded) == set(_BEFORE)
    for name, suffix in _AFTER_SUFFIX.items():
        assert upgraded[name].endswith(suffix), upgraded[name]

    # A rerun after a deploy that already applied it changes nothing.
    with context.begin_transaction():
        migration.upgrade()
    assert _definitions(connection) == upgraded

    with context.begin_transaction():
        migration.downgrade()
    assert _definitions(connection) == before
