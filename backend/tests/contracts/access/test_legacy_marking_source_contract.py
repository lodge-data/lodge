"""Legacy source evidence is private; only admitted table mappings are public."""

from sqlalchemy import text


def test_source_evidence_and_lineage_actor_proofs_are_not_runtime_writable(owner_engine):
    with owner_engine.connect() as connection:
        for table in (
            "marking_retirement_evidence",
            "legacy_marking_keys",
            "marking_source_provenance",
            "marking_lineage_actors",
            "marking_source_transfers",
        ):
            name = f"lodge_private.{table}"
            assert connection.scalar(
                text("SELECT relrowsecurity FROM pg_class WHERE oid=CAST(:name AS regclass)"),
                {"name": name},
            )
            assert not connection.scalar(
                text("SELECT has_table_privilege('lodge_app',:name,'SELECT,INSERT,UPDATE,DELETE')"),
                {"name": name},
            )
        functions = connection.execute(
            text(
                "SELECT p.proname,p.prosecdef,p.proconfig,has_function_priv"
                "ilege('lodge_app',p.oid,'EXECUTE') FROM pg_proc p JOIN "
                "pg_namespace n ON n.oid=p.pronamespace WHERE "
                "n.nspname='lodge_private' AND (p.proname LIKE '%marking%' "
                "OR p.proname='canonical_marking_ids')"
            )
        ).all()
        assert functions
        for name, _, settings, executable in functions:
            assert not executable, name
            assert "search_path=pg_catalog, public, pg_temp" in settings, name
        aliases = connection.execute(
            text(
                "SELECT p.proname,p.prosecdef,p.proconfig,has_function_priv"
                "ilege('lodge_app',p.oid,'EXECUTE') FROM pg_proc p WHERE "
                "p.proname IN "
                "('lodge_table_marking_keys','lodge_table_marking_key_map')"
            )
        ).all()
        assert len(aliases) == 2
        for name, definer, settings, executable in aliases:
            assert definer and executable, name
            assert "search_path=pg_catalog, public, pg_temp" in settings, name


def test_actual_lineage_mutations_use_enabled_statement_transition_guards(owner_engine):
    with owner_engine.connect() as connection:
        triggers = connection.execute(
            text(
                "SELECT t.tgtype,t.tgoldtable,t.tgnewtable,t.tgenabled FROM "
                "pg_trigger t JOIN pg_proc p ON p.oid=t.tgfoid WHERE "
                "t.tgrelid='public.asset_edges'::regclass AND "
                "p.proname='marking_edge_changed'"
            )
        ).all()
    assert len(triggers) == 3
    for trigger_type, old, new, enabled in triggers:
        assert trigger_type & 1 == 0
        assert old or new
        assert enabled == "O"
