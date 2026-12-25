"""Tenant report functions check their caller and keep up with the asset kinds.

The functions run as their owner and read every project, so each must verify the
tenant capability itself, be callable by the runtime role only, and return
aggregates (never record rows). The asset inventory is rendered from the
application's own per-kind selects; adding an asset kind fails this contract until
``python -m backend.migrations.tenant_asset_inventory`` writes the frozen SQL again.
"""

import re
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy import text

from backend.migrations import tenant_asset_inventory as inventory
from backend.modules.assets.registry import gallery_visible_kinds
from backend.modules.assets.workspace_query import _asset_table

pytestmark = pytest.mark.integration

_SQL = Path(inventory.__file__).parent / "sql"
_ENTRY_POINTS = (
    "public.lodge_admin_storage_footprint()",
    "public.lodge_admin_asset_health_summary()",
    "public.lodge_admin_asset_health_exceptions(integer)",
)


def test_the_frozen_inventory_matches_the_asset_kinds() -> None:
    expected = inventory.frozen_sql((_SQL / inventory.TEMPLATE).read_text())
    assert (_SQL / inventory.FROZEN).read_text() == expected
    frozen = (_SQL / inventory.FROZEN).read_text()
    for info in gallery_visible_kinds():
        if info.is_project_scoped:
            table_name = re.escape(_asset_table(info).name)
            assert re.search(rf"\bFROM\s+{table_name}\b", frozen), info.kind


def test_inventory_string_literals_are_typed_and_escaped() -> None:
    sql = inventory._literal_sql(sa.select(sa.literal("team's game")))
    assert "'team''s game'::VARCHAR" in sql


def test_every_entry_point_checks_the_capability_and_is_private(owner_engine) -> None:
    with owner_engine.connect() as connection:
        for signature in _ENTRY_POINTS:
            row = connection.execute(
                text(
                    "SELECT p.prosecdef, p.proconfig, pg_get_functiondef(p.oid), "
                    "EXISTS (SELECT 1 FROM aclexplode(coalesce(p.proacl, "
                    "acldefault('f', p.proowner))) a WHERE a.grantee = 0 "
                    "AND a.privilege_type = 'EXECUTE') "
                    "FROM pg_proc p WHERE p.oid = to_regprocedure(:signature)"
                ),
                {"signature": signature},
            ).one()
            definer, settings, definition, public_execute = row
            assert definer, signature
            assert any("search_path=pg_catalog, public, pg_temp" in value for value in settings)
            assert not public_execute, signature
            declaration = definition.split("BEGIN", 1)[0]
            assert "lodge_private.assert_tenant_capability('tenant.asset.manage')" in declaration
        for signature in (
            "lodge_private.assert_tenant_capability(text)",
            "lodge_private.tenant_asset_inventory(boolean, uuid, uuid[])",
        ):
            public_execute = connection.execute(
                text(
                    "SELECT EXISTS (SELECT 1 FROM aclexplode(coalesce(p.proacl, "
                    "acldefault('f', p.proowner))) a WHERE a.grantee = 0 "
                    "AND a.privilege_type = 'EXECUTE') "
                    "FROM pg_proc p WHERE p.oid = to_regprocedure(:signature)"
                ),
                {"signature": signature},
            ).scalar_one()
            assert not public_execute, signature


def test_the_tenant_capability_receipt_is_private_and_only_the_server_can_obtain_one(
    owner_engine,
) -> None:
    with owner_engine.connect() as connection:
        security = connection.execute(
            text(
                "SELECT relrowsecurity FROM pg_class "
                "WHERE oid = 'lodge_private.tenant_read_receipts'::regclass"
            )
        ).scalar_one()
        table_privileges = connection.execute(
            text(
                "SELECT count(*) FROM information_schema.role_table_grants "
                "WHERE table_schema = 'lodge_private' AND table_name = 'tenant_read_receipts' "
                "AND grantee IN ('PUBLIC', 'lodge_app')"
            )
        ).scalar_one()
        register = connection.execute(
            text(
                "SELECT p.prosecdef, pg_get_functiondef(p.oid) FROM pg_proc p WHERE p.oid = "
                "to_regprocedure('public.lodge_authorize_tenant_capability_read(text,text)')"
            )
        ).one()
        public_execute = connection.execute(
            text(
                "SELECT EXISTS (SELECT 1 FROM aclexplode(coalesce(p.proacl, "
                "acldefault('f', p.proowner))) a WHERE a.grantee = 0 "
                "AND a.privilege_type = 'EXECUTE') FROM pg_proc p WHERE p.oid = "
                "to_regprocedure('public.lodge_authorize_tenant_capability_read(text,text)')"
            )
        ).scalar_one()
    assert security
    assert table_privileges == 0
    assert register[0] and not public_execute
    # Registration is verified by the server's signature, bound to the stamped person, the
    # stamped tenant and the current transaction, and re-checks the capability.
    for required in (
        "lodge-db:tenant-capability-read",
        "pg_current_xact_id()",
        "lodge.principal_id",
        "lodge.tenant_id",
        "tenant_capability_held",
    ):
        assert required in register[1], required
