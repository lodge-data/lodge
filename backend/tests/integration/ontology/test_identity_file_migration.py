"""Exercise the shipped locator migration, including its reversible schema."""

import importlib

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import inspect

from backend.tests.support.owner_privileges import schema_owner


def test_locator_migration_round_trip(db_session):
    migration = importlib.import_module("backend.migrations.versions.0542_identity_file_locators")
    connection = db_session.connection()
    with schema_owner(connection), Operations.context(MigrationContext.configure(connection)):
        migration.downgrade()
        assert "data_table_identity_file_positions" not in inspect(connection).get_table_names()
        migration.upgrade()
    inspector = inspect(connection)
    assert {
        index["name"] for index in inspector.get_indexes("data_table_identity_file_positions")
    } == {"ix_identity_file_key"}
    foreign = inspector.get_foreign_keys("data_table_identity_file_indexes")
    assert {
        item["constrained_columns"][0]: item["options"].get("ondelete") for item in foreign
    } == {
        "project_id": "CASCADE",
        "project_branch_id": "CASCADE",
        "datatable_id": "CASCADE",
        "file_id": "CASCADE",
        "builder_run_id": "SET NULL",
    }
