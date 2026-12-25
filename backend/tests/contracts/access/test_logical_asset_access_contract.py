"""Copied assets share direct requirements without adding work to record reads."""

import pytest
from sqlalchemy import text

from backend.modules.assets.registry import all_kinds

pytestmark = pytest.mark.contract


def test_every_governed_asset_has_logical_access_write_hooks(owner_engine):
    with owner_engine.connect() as connection:
        hooks = set(
            connection.execute(
                text(
                    "SELECT c.relname, t.tgname FROM pg_trigger t "
                    "JOIN pg_class c ON c.oid=t.tgrelid "
                    "JOIN pg_namespace n ON n.oid=c.relnamespace "
                    "WHERE n.nspname='public' AND NOT t.tgisinternal"
                )
            ).all()
        )
        for asset in all_kinds():
            if asset.table_name == "projects":
                continue
            assert (
                connection.scalar(
                    text("SELECT lodge_private.access_asset_table(:kind)"),
                    {"kind": asset.kind.value},
                )
                == asset.table_name
            )
            for trigger in ("lodge_sync_logical_access", "zz_lodge_existing_asset_access"):
                assert (asset.table_name, trigger) in hooks
        assert ("project_branch_changes", "lodge_inherit_branch_access") in hooks


def test_logical_access_does_not_add_per_row_read_lookups(owner_engine):
    with owner_engine.connect() as connection:
        policies = connection.execute(
            text(
                "SELECT tablename, qual, with_check FROM pg_policies "
                "WHERE schemaname='public' AND policyname='lodge_record_access'"
            )
        ).all()
    assert policies
    for table, read, write in policies:
        for condition in (read, write):
            assert "access_tuple_id" in condition, table
            assert "logical_asset_access" not in condition, table
            assert "asset_access_instances" not in condition, table
