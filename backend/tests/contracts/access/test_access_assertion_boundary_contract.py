"""Database assertions preserve the boundary between verified services and SQL callers."""

import pytest
from sqlalchemy import text

pytestmark = pytest.mark.contract


def test_runtime_cannot_read_assertion_keys_or_mint_private_receipts(owner_engine):
    with owner_engine.connect() as connection:
        for relation in ("auth_assertion_key", "auth_claim_receipts", "access_admin_receipts"):
            assert not connection.scalar(
                text(
                    "SELECT has_table_privilege('lodge_app',:relation,"
                    "'SELECT,INSERT,UPDATE,DELETE')"
                ),
                {"relation": "lodge_private." + relation},
            ), relation
        for function in (
            "lodge_private.verify_auth_assertion(text,text,text)",
            "lodge_private.register_access_authorization(jsonb,text)",
        ):
            row = connection.execute(
                text(
                    "SELECT prosecdef,has_function_privilege('lodge_app',oid,'EXECUTE') "
                    "FROM pg_proc WHERE oid=CAST(:function AS regprocedure)"
                ),
                {"function": function},
            ).one()
            assert row == (False, False), function


def test_public_admission_verifies_a_fixed_audience_under_a_safe_search_path(owner_engine):
    with owner_engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT prosecdef,proconfig,pg_get_functiondef(oid) FROM pg_proc "
                "WHERE oid='lodge_authorize_access_admin(text,text)'::regprocedure"
            )
        ).one()
    assert row.prosecdef
    assert "search_path=pg_catalog, public, pg_temp" in row.proconfig
    assert "lodge_private.verify_auth_assertion" in row.pg_get_functiondef
    assert "'lodge-db:access-admin'" in row.pg_get_functiondef


def test_governance_metadata_keeps_restrictive_read_and_write_admission(owner_engine):
    with owner_engine.connect() as connection:
        for relation in (
            "access_dimensions",
            "access_keys",
            "access_rules",
            "access_key_authorities",
            "access_principal_links",
            "access_work",
            "access_principal_grants",
            "access_tuples",
        ):
            read = connection.execute(
                text(
                    "SELECT permissive,qual FROM pg_policies WHERE schemaname='public' "
                    "AND tablename=:relation AND policyname='lodge_access_private' AND cmd='SELECT'"
                ),
                {"relation": relation},
            ).one()
            assert read.permissive == "RESTRICTIVE", relation
            assert "lodge_access_admin_write_allowed" in read.qual, relation
            assert "'read'::text" in read.qual, relation
        for relation in ("principal_verified_claims", "access_principal_grants", "access_tuples"):
            writes = connection.execute(
                text(
                    "SELECT permissive,qual,with_check FROM pg_policies WHERE schemaname='public' "
                    "AND tablename=:relation AND policyname IN ('lodge_access_no_insert',"
                    "'lodge_access_no_update','lodge_access_no_delete')"
                ),
                {"relation": relation},
            ).all()
            assert len(writes) == 3, relation
            for permissive, using, check in writes:
                assert permissive == "RESTRICTIVE", relation
                assert using in (None, "false") and check in (None, "false"), relation


def test_work_state_guard_uses_invoker_identity_and_is_enabled(owner_engine):
    with owner_engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT t.tgenabled,p.prosecdef FROM pg_trigger t JOIN pg_proc p ON p.oid=t.tgfoid "
                "WHERE t.tgrelid='access_work'::regclass AND t.tgname='lodge_access_work_command'"
            )
        ).one()
    assert row == ("O", False)
