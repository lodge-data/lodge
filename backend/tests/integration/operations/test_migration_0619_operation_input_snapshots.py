"""Migration 0619 builds the input snapshot store, moves embedded snapshots in, and back out."""

from __future__ import annotations

import hashlib
import importlib
import json
import uuid
from collections.abc import Iterator

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from backend.models.knowledge.ontology_operation_input_snapshots import (
    OntologyOperationInputSnapshot,
)

pytestmark = pytest.mark.integration

_TABLE = "ontology_operation_input_snapshots"


def _snapshot(root: str, dependency: str, edge: str) -> dict:
    return {
        "schema_version": 1,
        "root_entity_id": root,
        "entities": [
            {"id": root, "entity_type": "episode", "properties": {"b": 1, "a": [1.5, "x"]}},
            {"id": dependency, "entity_type": "observation", "properties": {}},
        ],
        "relationships": [{"id": edge, "from_entity_id": root, "to_entity_id": dependency}],
        "traversal": {"direction": "both", "max_hops": 1},
    }


def _digest(snapshot: dict) -> str:
    return hashlib.sha256(
        json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


@pytest.fixture
def legacy_schema(engine, monkeypatch) -> Iterator[tuple[sa.Connection, object, uuid.UUID]]:
    migration = importlib.import_module(
        "backend.migrations.versions.0619_operation_input_snapshots"
    )
    isolated = sa.create_engine(engine.url)
    schema = f"input_snapshots_{uuid.uuid4().hex}"
    project_id = uuid.uuid4()
    try:
        with isolated.connect() as connection:
            connection.execute(sa.text(f'CREATE SCHEMA "{schema}"'))
            connection.execute(sa.text(f'SET search_path TO "{schema}"'))
            connection.execute(sa.text("CREATE TABLE projects (id uuid PRIMARY KEY)"))
            connection.execute(sa.text("CREATE TABLE project_branches (id uuid PRIMARY KEY)"))
            connection.execute(
                sa.text(
                    "CREATE TABLE ontology_operation_runs (id uuid PRIMARY KEY, tenant_id uuid, "
                    "project_id uuid NOT NULL, project_branch_id uuid, "
                    "result jsonb NOT NULL DEFAULT '{}')"
                )
            )
            connection.execute(sa.text("INSERT INTO projects VALUES (:id)"), {"id": project_id})
            connection.commit()
            monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))
            yield connection, migration, project_id
    finally:
        with isolated.connect() as connection:
            connection.execute(sa.text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            connection.commit()
        isolated.dispose()


def _insert_run(connection: sa.Connection, project_id: uuid.UUID, result: dict) -> uuid.UUID:
    run_id = uuid.uuid4()
    connection.execute(
        sa.text(
            "INSERT INTO ontology_operation_runs (id, tenant_id, project_id, result) "
            "VALUES (:id, :tenant, :project, CAST(:result AS jsonb))"
        ),
        {"id": run_id, "tenant": uuid.uuid4(), "project": project_id, "result": json.dumps(result)},
    )
    return run_id


def _result(connection: sa.Connection, run_id: uuid.UUID) -> dict:
    return connection.execute(
        sa.text("SELECT result FROM ontology_operation_runs WHERE id = :id"), {"id": run_id}
    ).scalar_one()


def test_upgrade_moves_embedded_snapshots_and_downgrade_restores_them(legacy_schema) -> None:
    connection, migration, project_id = legacy_schema
    assert migration.down_revision == "0618"
    root, dependency, edge = (str(uuid.uuid4()) for _ in range(3))
    snapshot = _snapshot(root, dependency, edge)
    legacy = {
        "adapter": "function",
        "result": {"outputs": []},
        "graph_snapshot": snapshot,
        "graph_snapshot_sha256": _digest(snapshot),
    }
    moved_run = _insert_run(connection, project_id, legacy)
    plain_run = _insert_run(connection, project_id, {"adapter": "noop"})
    connection.commit()

    with connection.begin():
        migration.upgrade()

    inspector = sa.inspect(connection)
    model = OntologyOperationInputSnapshot.__table__
    columns = {column["name"]: column for column in inspector.get_columns(_TABLE)}
    assert set(columns) == {column.name for column in model.columns}
    for column in model.columns:
        assert columns[column.name]["nullable"] == column.nullable, column.name
    assert {index["name"] for index in inspector.get_indexes(_TABLE)} == {
        index.name for index in model.indexes
    }
    assert {check["name"] for check in inspector.get_check_constraints(_TABLE)} == {
        constraint.name
        for constraint in model.constraints
        if isinstance(constraint, sa.CheckConstraint)
    }

    moved = _result(connection, moved_run)
    assert "graph_snapshot" not in moved
    assert moved["graph_snapshot_sha256"] == legacy["graph_snapshot_sha256"]
    assert moved["graph_snapshot_index"] == {
        "schema_version": 1,
        "root_entity_id": root,
        "entity_ids": [root, dependency],
        "relationship_ids": [edge],
        "traversal": snapshot["traversal"],
    }
    assert moved["result"] == legacy["result"]
    assert _result(connection, plain_run) == {"adapter": "noop"}
    stored = connection.execute(
        sa.text(f"SELECT operation_run_id, sha256, snapshot FROM {_TABLE}")
    ).all()
    assert len(stored) == 1
    assert stored[0].operation_run_id == moved_run
    assert hashlib.sha256(stored[0].snapshot.encode()).hexdigest() == stored[0].sha256
    assert json.loads(stored[0].snapshot) == snapshot

    with pytest.raises(sa.exc.DBAPIError, match="content is immutable"):
        with connection.begin_nested():
            connection.execute(sa.text(f"UPDATE {_TABLE} SET snapshot = '{{}}'"))
    with pytest.raises(sa.exc.IntegrityError):
        with connection.begin_nested():
            connection.execute(
                sa.text(
                    f"INSERT INTO {_TABLE} (id, project_id, operation_run_id, sha256, snapshot) "
                    "VALUES (gen_random_uuid(), :project, :run, :sha, '{}')"
                ),
                {"project": project_id, "run": moved_run, "sha": "a" * 64},
            )
    connection.commit()

    with connection.begin():
        migration.downgrade()

    assert _TABLE not in sa.inspect(connection).get_table_names()
    assert _result(connection, moved_run) == legacy
    assert _result(connection, plain_run) == {"adapter": "noop"}
    assert (
        connection.execute(
            sa.text(
                "SELECT count(*) FROM pg_proc "
                "WHERE proname = 'reject_ontology_operation_input_snapshot_rewrite' "
                "AND pronamespace = to_regnamespace(current_schema())"
            )
        ).scalar_one()
        == 0
    )


def test_upgrade_refuses_a_snapshot_that_does_not_match_its_digest(legacy_schema) -> None:
    connection, migration, project_id = legacy_schema
    snapshot = _snapshot(str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4()))
    good = _insert_run(
        connection,
        project_id,
        {"graph_snapshot": snapshot, "graph_snapshot_sha256": _digest(snapshot)},
    )
    forged = _insert_run(
        connection,
        project_id,
        {"graph_snapshot": snapshot, "graph_snapshot_sha256": "0" * 64},
    )
    unhashed = _insert_run(connection, project_id, {"graph_snapshot": snapshot})
    connection.commit()

    with pytest.raises(RuntimeError) as failure:
        with connection.begin():
            migration.upgrade()

    assert str(forged) in str(failure.value)
    assert str(unhashed) in str(failure.value)
    assert str(good) not in str(failure.value)
    assert _TABLE not in sa.inspect(connection).get_table_names()
    assert "graph_snapshot" in _result(connection, good)
