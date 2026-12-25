"""Sharing receivers cannot expose their canonical storage as a SQL backdoor."""

import pytest
from sqlalchemy import text

pytestmark = pytest.mark.contract


def test_sharing_public_receivers_keep_exact_admission_and_private_audit(owner_engine):
    with owner_engine.connect() as connection:
        for name in (
            "lodge_asset_sharing",
            "lodge_update_asset_sharing",
            "lodge_asset_sharing_options",
            "lodge_asset_sharing_jobs",
            "lodge_control_asset_sharing_job",
        ):
            row = connection.execute(
                text(
                    "SELECT prosecdef,proconfig,pg_get_functiondef(oid) "
                    "FROM pg_proc WHERE pronamespace='public'::regnamespace AND proname=:name"
                ),
                {"name": name},
            ).one()
            assert row.prosecdef and "search_path=pg_catalog, public, pg_temp" in row.proconfig
            assert "lodge_private.sharing_admit" in row.pg_get_functiondef
        assert not connection.scalar(
            text(
                "SELECT has_table_privilege('lodge_app',"
                "'lodge_private.access_sharing_decisions','SELECT,INSERT,UPDATE,DELETE')"
            )
        )
        assert connection.scalar(
            text(
                "SELECT relrowsecurity FROM pg_class WHERE "
                "oid='lodge_private.access_sharing_decisions'::regclass"
            )
        )
        for name in ("sharing_source", "sharing_state", "sharing_revision", "sharing_admit"):
            assert not connection.scalar(
                text(
                    "SELECT has_function_privilege('lodge_app',oid,'EXECUTE') "
                    "FROM pg_proc WHERE pronamespace='lodge_private'::regnamespace "
                    "AND proname=:name"
                ),
                {"name": name},
            )
