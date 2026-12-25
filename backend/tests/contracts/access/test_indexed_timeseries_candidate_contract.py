"""Indexed candidate reads stay bound to their reviewed RLS policy model."""

from sqlalchemy import text


def test_indexed_candidate_probe_is_private_bounded_and_tracks_policies(owner_engine):
    with owner_engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT p.prosecdef, p.provolatile, p.proconfig, pg_get_functiondef(p.oid), "
                "EXISTS (SELECT 1 FROM aclexplode(coalesce(p.proacl, "
                "acldefault('f',p.proowner))) a WHERE a.grantee=0 "
                "AND a.privilege_type='EXECUTE') "
                "FROM pg_proc p WHERE p.oid=to_regprocedure("
                "'public.lodge_indexed_timeseries_candidates(uuid,uuid,text,text[],integer)')"
            )
        ).one()
        guard = connection.execute(
            text(
                "SELECT p.prosecdef, p.provolatile, pg_get_functiondef(p.oid), "
                "EXISTS (SELECT 1 FROM aclexplode(coalesce(p.proacl, "
                "acldefault('f',p.proowner))) a WHERE a.grantee=0 "
                "AND a.privilege_type='EXECUTE') "
                "FROM pg_proc p WHERE p.oid=to_regprocedure("
                "'lodge_private.indexed_timeseries_policy_valid()')"
            )
        ).one()
        actual = connection.scalar(
            text(
                "SELECT encode(public.digest(convert_to("
                "string_agg(concat_ws('|',tablename,policyname,permissive,roles::text,cmd,"
                "coalesce(qual,''),coalesce(with_check,'')), E'\\n' "
                "ORDER BY tablename,policyname),'UTF8'),'sha256'),'hex') "
                "FROM pg_policies WHERE schemaname='public' AND tablename IN "
                "('entity_timeseries_cache','entity_timeseries_source_refs',"
                "'principal_visible_tuples','projects') AND cmd IN ('SELECT','ALL')"
            )
        )
    security_definer, volatility, settings, definition, public_execute = row
    assert security_definer and volatility == "s"
    assert any("search_path=pg_catalog, public, pg_temp" in value for value in settings)
    assert not public_execute
    guard_definer, guard_volatility, guard_definition, guard_public_execute = guard
    assert guard_definer and guard_volatility == "v" and not guard_public_execute
    assert actual in guard_definition
    for required in (
        "lodge_has_access_principal()",
        "has_column_privilege",
        "has_function_privilege",
    ):
        assert required in guard_definition
    for required in (
        "indexed_timeseries_policy_valid()",
        "transaction_isolation",
        "lodge_access_held_ids('entity'",
        "lodge_hidden_properties('entity'",
        "lodge_property_hidden_entities()",
        "principal_visible_tuples",
        "p_limit NOT BETWEEN 1 AND 257",
    ):
        assert required in definition
