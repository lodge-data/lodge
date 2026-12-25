"""The installed tenant reports use the same width as their source inventory."""

import importlib

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text

from backend.models.file_asset import FileAsset
from backend.tests.support.database_roles import owner_role
from backend.tests.support.historical_access import database_at_revision

pytestmark = pytest.mark.integration


def test_upgrade_and_downgrade_keep_tenant_inventory_callable(database_url, monkeypatch):
    migration = importlib.import_module("backend.migrations.versions.0846_tenant_asset_size_bigint")
    # Later revisions replace the policies this function's callers rely on.
    with (
        database_at_revision(database_url, migration.revision) as owner_engine,
        owner_engine.connect() as connection,
    ):
        transaction = connection.begin()
        monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))
        try:
            migration.downgrade()
            assert (
                "size_metric integer"
                in connection.execute(
                    text(
                        "SELECT pg_get_function_result("
                        "'lodge_private.tenant_asset_inventory(boolean,uuid,uuid[])'::regprocedure)"
                    )
                ).scalar_one()
            )
            migration.upgrade()
            assert (
                "size_metric bigint"
                in connection.execute(
                    text(
                        "SELECT pg_get_function_result("
                        "'lodge_private.tenant_asset_inventory(boolean,uuid,uuid[])'::regprocedure)"
                    )
                ).scalar_one()
            )
            connection.execute(
                text(
                    "SELECT * FROM lodge_private.tenant_asset_inventory("
                    "false, NULL, ARRAY[]::uuid[])"
                )
            ).all()
            connection.execute(
                text(
                    "SELECT * FROM lodge_private.tenant_asset_statuses("
                    "false, NULL, ARRAY[]::uuid[])"
                )
            ).all()
        finally:
            transaction.rollback()


def test_inventory_returns_sizes_beyond_integer_range(db_session, project):
    asset = FileAsset(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Large file",
        filename="large.dat",
        blob_key="test/large.dat",
        size_bytes=3_000_000_000,
    )
    db_session.add(asset)
    db_session.flush()
    with owner_role(db_session):
        size = db_session.execute(
            text(
                "SELECT size_metric FROM lodge_private.tenant_asset_inventory("
                "false, NULL, ARRAY[]::uuid[]) WHERE id = :id"
            ),
            {"id": asset.id},
        ).scalar_one()
    assert size == 3_000_000_000
