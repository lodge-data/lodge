"""Sticky seals stay private and every protected asset participates in versioning."""

from sqlalchemy import text

from backend.modules.assets.registry import all_kinds


def test_seal_evidence_and_publication_are_not_runtime_writable(owner_engine):
    with owner_engine.connect() as connection:
        for table in ("sealed_requirements", "sealed_removal_approvals"):
            assert connection.scalar(
                text("SELECT relrowsecurity FROM pg_class WHERE oid=CAST(:name AS regclass)"),
                {"name": f"lodge_private.{table}"},
            )
            assert not connection.scalar(
                text("SELECT has_table_privilege('lodge_app',:name,'SELECT,INSERT,UPDATE,DELETE')"),
                {"name": f"lodge_private.{table}"},
            )
        functions = connection.execute(
            text(
                "SELECT "
                "p.oid::regprocedure::text,p.proconfig,"
                "has_function_privilege('lodge_app',p.oid,'EXECUTE') "
                "FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE "
                "n.nspname='lodge_private' "
                "AND (p.proname LIKE '%sealed%' OR p.proname IN ('restore_live_seal'))"
            )
        ).all()
        assert functions
        for name, settings, runtime in functions:
            assert not runtime, name
            assert "search_path=pg_catalog, public, pg_temp" in settings, name


def test_every_canonical_asset_clocks_mutations_and_restores_retained_seals(owner_engine):
    tables = {module.table_name for module in all_kinds()} - {"projects"}
    with owner_engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT c.relname,p.proname,count(*) FROM pg_trigger t JOIN pg_class c ON "
                "c.oid=t.tgrelid "
                "JOIN pg_proc p ON p.oid=t.tgfoid WHERE t.tgenabled='O' AND "
                "p.proname IN ('clock_sealed_content','restore_live_seal') GROUP BY "
                "c.relname,p.proname"
            )
        ).all()
    coverage = {(table, function): count for table, function, count in rows}
    for table in tables:
        assert coverage.get((table, "clock_sealed_content"), 0) == 3, table
        assert coverage.get((table, "restore_live_seal"), 0) == 1, table


def test_authenticated_receivers_cannot_accept_another_persons_identity(owner_engine):
    with owner_engine.connect() as connection:
        arguments = connection.execute(
            text(
                "SELECT proname,proargnames,prosecdef FROM pg_proc p JOIN pg_namespace n ON "
                "n.oid=p.pronamespace "
                "WHERE n.nspname='public' AND p.proname IN "
                "('lodge_approve_sealed_removal','lodge_withdraw_sealed_removal')"
            )
        ).all()
    assert len(arguments) == 2
    for name, names, definer in arguments:
        assert definer, name
        assert not any(
            "actor" in argument or "user" in argument or "approver" in argument
            for argument in names
        ), name
