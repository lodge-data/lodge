"""Migration 0631 builds the revision store, backfills revision 1, and reverses cleanly."""

from __future__ import annotations

import importlib
import json
import uuid
from collections.abc import Iterator

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.models.knowledge.ontology_operation_type_revisions import (
    OntologyOperationTypeRevision,
)
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.modules.ontology.operations.type_revisions import POLICY_FIELDS, definition_sha256

pytestmark = pytest.mark.integration

_TABLE = "ontology_operation_type_revisions"
_RUN_COLUMNS = {
    "operation_type_revision_id",
    "executed_operation_type_revision_id",
    "function_source_sha256",
}
MIGRATION = importlib.import_module("backend.migrations.versions.0631_operation_type_revisions")


@pytest.fixture
def legacy_schema(owner_engine: Engine) -> Iterator[tuple[sa.Connection, MigrationContext]]:
    """A schema at 0630: operation types and runs, no revision store."""

    schema = f"operation_type_revisions_{uuid.uuid4().hex}"
    with owner_engine.connect() as connection:
        connection.execute(sa.text(f'CREATE SCHEMA "{schema}"'))
        # Session level: the migration's lock-retried steps commit on their own.
        connection.execute(sa.text(f'SET search_path TO "{schema}"'))
        for statement in (
            "CREATE TABLE projects (id uuid PRIMARY KEY)",
            "CREATE TABLE project_branches (id uuid PRIMARY KEY)",
            "CREATE TABLE users (id uuid PRIMARY KEY)",
            "CREATE TABLE ontology_operation_type_definitions ("
            "id uuid PRIMARY KEY, tenant_id uuid, project_id uuid NOT NULL, "
            "project_branch_id uuid, name varchar(64) NOT NULL, "
            "target_entity_type varchar(64) NOT NULL, "
            "allowed_source_states jsonb NOT NULL DEFAULT '[]', resulting_state varchar(64), "
            "approval_policy jsonb NOT NULL DEFAULT '{}', "
            "parameter_schema jsonb NOT NULL DEFAULT '{}', "
            "effect_schema jsonb NOT NULL DEFAULT '{}', "
            "execution_adapter varchar(64) NOT NULL DEFAULT 'noop', "
            "adapter_config jsonb NOT NULL DEFAULT '{}', "
            "side_effect_kind varchar(64) NOT NULL DEFAULT 'none', "
            "status varchar(32) NOT NULL DEFAULT 'active', created_by uuid)",
            "CREATE TABLE ontology_operation_runs (id uuid PRIMARY KEY, "
            "operation_type_id uuid NOT NULL)",
        ):
            connection.execute(sa.text(statement))
        connection.commit()
        try:
            yield connection, MigrationContext.configure(connection)
        finally:
            connection.rollback()
            connection.execute(sa.text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            connection.commit()


def _insert_type(connection: sa.Connection, **values: object) -> uuid.UUID:
    type_id = uuid.uuid4()
    row = {
        "id": type_id,
        "tenant_id": uuid.uuid4(),
        "project_id": values.pop("project_id"),
        "project_branch_id": values.pop("project_branch_id", None),
        "name": values.pop("name"),
        "target_entity_type": "permit",
        "allowed_source_states": json.dumps(values.pop("allowed_source_states", [])),
        "resulting_state": values.pop("resulting_state", None),
        "approval_policy": json.dumps(values.pop("approval_policy", {})),
        "adapter_config": json.dumps(values.pop("adapter_config", {})),
        "execution_adapter": values.pop("execution_adapter", "noop"),
        "status": values.pop("status", "active"),
        "created_by": values.pop("created_by", None),
    }
    assert not values
    connection.execute(
        sa.text(
            "INSERT INTO ontology_operation_type_definitions (id, tenant_id, project_id, "
            "project_branch_id, name, target_entity_type, allowed_source_states, "
            "resulting_state, approval_policy, adapter_config, execution_adapter, status, "
            "created_by) VALUES (:id, :tenant_id, :project_id, :project_branch_id, :name, "
            ":target_entity_type, CAST(:allowed_source_states AS jsonb), :resulting_state, "
            "CAST(:approval_policy AS jsonb), CAST(:adapter_config AS jsonb), "
            ":execution_adapter, :status, :created_by)"
        ),
        row,
    )
    return type_id


def _type_definition(connection: sa.Connection, type_id: uuid.UUID) -> dict:
    row = (
        connection.execute(
            sa.text(
                f"SELECT {', '.join(POLICY_FIELDS)} "
                "FROM ontology_operation_type_definitions WHERE id = :id"
            ),
            {"id": type_id},
        )
        .mappings()
        .one()
    )
    return dict(row)


def test_upgrade_backfills_revision_one_and_downgrade_removes_the_store(
    legacy_schema, monkeypatch: pytest.MonkeyPatch
) -> None:
    connection, context = legacy_schema
    assert MIGRATION.down_revision == "0630"
    project_id, branch_id, user_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    connection.execute(sa.text("INSERT INTO projects VALUES (:id)"), {"id": project_id})
    connection.execute(sa.text("INSERT INTO project_branches VALUES (:id)"), {"id": branch_id})
    connection.execute(sa.text("INSERT INTO users VALUES (:id)"), {"id": user_id})
    active = _insert_type(
        connection,
        project_id=project_id,
        name="review_permit",
        allowed_source_states=["submitted"],
        resulting_state="reviewed",
        approval_policy={"requires_approval": True, "approver_roles": ["inspector"]},
        created_by=user_id,
    )
    archived = _insert_type(
        connection,
        project_id=project_id,
        project_branch_id=branch_id,
        name="score_permit",
        execution_adapter="function",
        adapter_config={"function_id": str(uuid.uuid4()), "weight": 1.50},
        status="archived",
    )
    run_id = uuid.uuid4()
    connection.execute(
        sa.text("INSERT INTO ontology_operation_runs VALUES (:id, :type)"),
        {"id": run_id, "type": active},
    )
    connection.commit()

    monkeypatch.setattr(MIGRATION, "op", Operations(context))
    with context.begin_transaction():
        MIGRATION.upgrade()

    inspector = sa.inspect(connection)
    model = OntologyOperationTypeRevision.__table__
    columns = {column["name"]: column for column in inspector.get_columns(_TABLE)}
    assert set(columns) == {column.name for column in model.columns}
    for column in model.columns:
        assert columns[column.name]["nullable"] == column.nullable, column.name
    assert {index["name"] for index in inspector.get_indexes(_TABLE)} == {
        index.name for index in model.indexes
    }
    assert {check["name"] for check in inspector.get_check_constraints(_TABLE)} == {
        "ck_ontology_operation_type_revision_number",
        "ck_ontology_operation_type_revision_sha256",
        "ck_ontology_operation_type_revision_object",
    }
    run_columns = {
        column["name"]: column
        for column in inspector.get_columns(OntologyOperationRun.__tablename__)
    }
    assert _RUN_COLUMNS <= set(run_columns)
    run_model = OntologyOperationRun.__table__
    assert {index["name"] for index in inspector.get_indexes(run_model.name)} >= {
        index.name for index in run_model.indexes if index.columns.keys()[0] in _RUN_COLUMNS
    }
    assert {
        tuple(fk["constrained_columns"]): fk["referred_table"]
        for fk in inspector.get_foreign_keys(run_model.name)
    } == {
        ("operation_type_revision_id",): _TABLE,
        ("executed_operation_type_revision_id",): _TABLE,
    }

    revisions = {
        row.operation_type_id: row
        for row in connection.execute(sa.text(f"SELECT * FROM {_TABLE}")).all()
    }
    assert set(revisions) == {active, archived}
    session = Session(bind=connection)
    for type_id, branch in ((active, None), (archived, branch_id)):
        revision = revisions[type_id]
        definition = _type_definition(connection, type_id)
        assert revision.revision == 1
        assert revision.definition == definition
        assert revision.project_branch_id == branch
        assert revision.project_id == project_id
        # Nobody is recorded as having written revision 1: it describes the
        # type as the migration found it, not its creation.
        assert revision.created_by is None
        # The backfilled digest is the one the application computes, so the
        # first run after the upgrade records revision 1 instead of a new one.
        assert revision.definition_sha256 == definition_sha256(session, definition)
    assert revisions[archived].definition["status"] == "archived"
    assert revisions[active].definition["approval_policy"]["approver_roles"] == ["inspector"]
    assert connection.execute(
        sa.text(
            "SELECT operation_type_revision_id, executed_operation_type_revision_id, "
            "function_source_sha256 FROM ontology_operation_runs WHERE id = :id"
        ),
        {"id": run_id},
    ).one() == (None, None, None)
    with pytest.raises(sa.exc.DBAPIError, match="immutable"):
        connection.execute(
            sa.text(f"UPDATE {_TABLE} SET revision = 2 WHERE operation_type_id = :id"),
            {"id": active},
        )
    connection.rollback()

    with context.begin_transaction():
        MIGRATION.downgrade()

    inspector = sa.inspect(connection)
    assert _TABLE not in inspector.get_table_names()
    assert _RUN_COLUMNS.isdisjoint(
        {column["name"] for column in inspector.get_columns("ontology_operation_runs")}
    )
    assert (
        connection.execute(
            sa.text(
                "SELECT count(*) FROM pg_proc "
                "WHERE proname = 'reject_ontology_operation_type_revision_rewrite' "
                "AND pronamespace = current_schema()::regnamespace"
            )
        ).scalar_one()
        == 0
    )
