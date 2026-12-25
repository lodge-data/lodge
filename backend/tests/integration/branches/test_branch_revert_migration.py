"""Revert action migration preserves audit rows and refuses lossy downgrade."""

import importlib
import uuid

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError


def test_revert_action_upgrade_and_downgrade(database_url, monkeypatch):
    engine = create_engine(database_url)
    schema = f"branch_revert_{uuid.uuid4().hex}"
    migration = importlib.import_module("backend.migrations.versions.0585_branch_revert_runs")
    try:
        with engine.connect() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            connection.execute(text(f'SET search_path TO "{schema}"'))
            connection.execute(
                text(
                    "CREATE TABLE project_branch_merge_runs (action text NOT NULL, "
                    "audit text NOT NULL, CONSTRAINT ck_project_branch_merge_run_action "
                    "CHECK (action IN ('merge','delete','stage','unstage','commit')))"
                )
            )
            connection.execute(
                text("INSERT INTO project_branch_merge_runs VALUES ('merge','original')")
            )
            connection.commit()
            monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))
            migration.upgrade()
            connection.execute(
                text("INSERT INTO project_branch_merge_runs VALUES ('revert','retained')")
            )
            connection.commit()
            with pytest.raises(IntegrityError):
                migration.downgrade()
            connection.rollback()
            assert connection.execute(
                text("SELECT action,audit FROM project_branch_merge_runs ORDER BY action")
            ).all() == [("merge", "original"), ("revert", "retained")]
            connection.execute(text("DELETE FROM project_branch_merge_runs WHERE action='revert'"))
            connection.commit()
            migration.downgrade()
            connection.commit()
            with pytest.raises(IntegrityError):
                connection.execute(
                    text("INSERT INTO project_branch_merge_runs VALUES ('revert','refused')")
                )
            connection.rollback()
            migration.upgrade()
            connection.commit()
    finally:
        with engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        engine.dispose()
