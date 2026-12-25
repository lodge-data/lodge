"""Column-key maintenance cannot be invoked or certified by request SQL."""

import pytest
from sqlalchemy import text

pytestmark = pytest.mark.contract


def test_column_key_maintenance_is_private_invoker_only(owner_engine):
    with owner_engine.connect() as connection:
        for function in (
            "lodge_private.merge_column_originals(jsonb)",
            "lodge_private.table_column_key_evidence(uuid,uuid)",
            "lodge_private.record_table_column_key_review(uuid,uuid,jsonb,jsonb,jsonb,text)",
            "lodge_private.assert_table_column_keys_ready()",
        ):
            row = connection.execute(
                text(
                    "SELECT prosecdef,proconfig,has_function_privilege('lodge_app',oid,'EXECUTE') "
                    "FROM pg_proc WHERE oid=CAST(:function AS regprocedure)"
                ),
                {"function": function},
            ).one()
            assert not row.prosecdef and not row.has_function_privilege, function
            assert "search_path=pg_catalog, public, pg_temp" in row.proconfig, function
        assert connection.scalar(
            text(
                "SELECT relrowsecurity FROM pg_class WHERE "
                "oid='lodge_private.table_column_key_reviews'::regclass"
            )
        )
        assert not connection.scalar(
            text(
                "SELECT has_table_privilege('lodge_app',"
                "'lodge_private.table_column_key_reviews',"
                "'SELECT,INSERT,UPDATE,DELETE')"
            )
        )


def test_saved_table_payloads_respect_current_quarantine_holds(owner_engine):
    with owner_engine.connect() as connection:
        for table in ("asset_versions", "collab_documents", "datatable_schema_snapshots"):
            policy = connection.execute(
                text(
                    "SELECT permissive,qual FROM pg_policies WHERE schemaname='public' "
                    "AND tablename=:table AND policyname='lodge_table_column_key_review' "
                    "AND cmd='SELECT'"
                ),
                {"table": table},
            ).one()
            assert policy.permissive == "RESTRICTIVE", table
            assert "lodge_access_held_targets" in policy.qual, table
