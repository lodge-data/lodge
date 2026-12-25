"""Marking authority never grants an unsigned privileged database entry point."""

from sqlalchemy import text


def test_only_signed_marking_receiver_is_runtime_callable(owner_engine):
    with owner_engine.connect() as connection:
        receivers = connection.execute(
            text(
                "SELECT p.proargnames,p.prosecdef,p.proconfig,"
                "has_function_privilege('lodge_app',p.oid,'EXECUTE') "
                "FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace "
                "WHERE n.nspname='public' AND p.proname='lodge_operate_marking'"
            )
        ).all()
    assert len(receivers) == 1
    arguments, definer, settings, executable = receivers[0]
    assert arguments == ["p_payload", "p_signature"]
    assert definer and executable
    assert "search_path=pg_catalog, public, pg_temp" in settings


def test_operator_metadata_and_mutations_remain_private(owner_engine):
    with owner_engine.connect() as connection:
        helpers = connection.execute(
            text(
                "SELECT p.proname,p.proconfig,"
                "has_function_privilege('lodge_app',p.oid,'EXECUTE') "
                "FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace "
                "WHERE n.nspname='lodge_private' AND (p.proname LIKE '%marking%' "
                "OR p.proname IN ('key_action_authorized','scoped_sealed_metadata'))"
            )
        ).all()
        for table in ("steward_markings", "marking_operator_audit"):
            assert not connection.scalar(
                text(
                    "SELECT has_table_privilege('lodge_app',:table,'SELECT,INSERT,UPDATE,DELETE')"
                ),
                {"table": f"lodge_private.{table}"},
            )
    assert helpers
    for name, settings, executable in helpers:
        assert not executable, name
        assert "search_path=pg_catalog, public, pg_temp" in settings, name
