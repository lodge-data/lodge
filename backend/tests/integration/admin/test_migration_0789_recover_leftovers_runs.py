"""Migration 0789 admits recovery runs and never erases one on downgrade.

``recover_leftovers`` is 17 characters; before 0789 the action column held 16,
so every recovery run failed to insert.
"""

from __future__ import annotations

import importlib
import uuid
from collections.abc import Iterator

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError

pytestmark = pytest.mark.integration

MIGRATION = importlib.import_module(
    "backend.migrations.versions.0789_branch_recover_leftovers_runs"
)


@pytest.fixture
def schema(owner_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> Iterator[sa.Connection]:
    name = f"branch_recover_0789_{uuid.uuid4().hex}"
    with owner_engine.connect() as connection:
        connection.execute(sa.text(f'CREATE SCHEMA "{name}"'))
        connection.execute(sa.text(f'SET search_path TO "{name}"'))
        connection.execute(
            sa.text(
                "CREATE TABLE project_branch_merge_runs (action varchar(16) NOT NULL, "
                "audit text NOT NULL, CONSTRAINT ck_project_branch_merge_run_action CHECK "
                "(action IN ('merge','delete','stage','unstage','commit','revert','rebase')))"
            )
        )
        connection.execute(
            sa.text("INSERT INTO project_branch_merge_runs VALUES ('rebase', 'original')")
        )
        connection.commit()
        monkeypatch.setattr(MIGRATION, "op", Operations(MigrationContext.configure(connection)))
        try:
            yield connection
        finally:
            connection.rollback()
            connection.execute(sa.text(f'DROP SCHEMA "{name}" CASCADE'))
            connection.commit()


def _insert(connection: sa.Connection, action: str, audit: str) -> None:
    connection.execute(
        sa.text("INSERT INTO project_branch_merge_runs VALUES (:action, :audit)"),
        {"action": action, "audit": audit},
    )
    connection.commit()


def test_upgrade_admits_recovery_runs_and_keeps_existing_rows(schema: sa.Connection) -> None:
    with pytest.raises(DBAPIError):
        _insert(schema, "recover_leftovers", "refused before 0789")
    schema.rollback()

    MIGRATION.upgrade()
    _insert(schema, "recover_leftovers", "recovered")

    assert schema.execute(
        sa.text("SELECT action, audit FROM project_branch_merge_runs ORDER BY audit")
    ).all() == [("rebase", "original"), ("recover_leftovers", "recovered")]
    with pytest.raises(DBAPIError):
        _insert(schema, "unknown", "still refused")
    schema.rollback()


def test_downgrade_never_erases_a_recovery(schema: sa.Connection) -> None:
    MIGRATION.upgrade()
    _insert(schema, "recover_leftovers", "recovered")

    with pytest.raises(DBAPIError):
        MIGRATION.downgrade()
    schema.rollback()
    assert (
        schema.execute(
            sa.text(
                "SELECT count(*) FROM project_branch_merge_runs WHERE action = 'recover_leftovers'"
            )
        ).scalar_one()
        == 1
    )

    schema.execute(
        sa.text("DELETE FROM project_branch_merge_runs WHERE action = 'recover_leftovers'")
    )
    schema.commit()
    MIGRATION.downgrade()
    with pytest.raises(DBAPIError):
        _insert(schema, "recover_leftovers", "refused after downgrade")
    schema.rollback()
