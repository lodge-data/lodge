"""Window candidate lookup retains the reviewed access boundary."""

import pytest
from sqlalchemy import text


@pytest.mark.parametrize("paged", [False, True])
def test_window_probe_keeps_the_reviewed_guards_and_bounded_fallback(owner_engine, paged):
    name = (
        "lodge_paged_window_timeseries_candidates"
        if paged
        else "lodge_window_timeseries_candidates"
    )
    signature = (
        f"public.{name}(uuid,uuid,text,text[],integer,jsonb,"
        "timestamp without time zone,timestamp without time zone" + (",uuid)" if paged else ")")
    )
    with owner_engine.connect() as connection:
        row = connection.execute(
            text("""
            SELECT p.prosecdef, p.provolatile, p.proconfig, pg_get_functiondef(p.oid),
                   EXISTS (SELECT 1 FROM aclexplode(
                     coalesce(p.proacl, acldefault('f', p.proowner))) a
                     WHERE a.grantee = 0 AND a.privilege_type = 'EXECUTE') AS public_execute
            FROM pg_proc p WHERE p.oid = to_regprocedure(:signature)
            """),
            {"signature": signature},
        ).one()
    assert row.prosecdef and row.provolatile == "s"
    assert row.proconfig == ["search_path=pg_catalog, public, pg_temp"]
    assert not row.public_execute
    definition = row.pg_get_functiondef
    assert definition.count("lodge_private.indexed_timeseries_policy_valid()") == 2
    for required in (
        "p_project = ANY (ARRAY(SELECT readable.project_id",
        "NULLIF(current_setting('lodge.viewer_project_id', true), '')::uuid",
        "cache.property_name = p_property",
        "'public.entity_timeseries_cache', 'observed_at', 'SELECT'",
        "cardinality(array_remove(cache.observed_at, NULL))",
        "JOIN seed narrowed ON narrowed.source_ref_id = cache.source_ref_id",
        "hidden.target_id = raw.entity_id",
        "hidden.property_name = raw.property_name",
        "hidden.target_id = matched.entity_id",
        "hidden.property_name = matched.key",
        "matched.entity_id <> ALL",
        "matched.access_tuple_id IS NOT NULL AND NOT EXISTS",
        "HAVING count(DISTINCT matches.key) = (SELECT count(*) FROM required_filters)",
        "HAVING bool_and(checked.is_denied)",
        "SELECT false, NULL::uuid FROM overflow WHERE overflow.exceeded",
        "p_start IS NULL OR p_end IS NULL OR p_start > p_end",
    ):
        assert required in definition
    if paged:
        assert "p_after IS NULL OR source.id > p_after" in definition
        assert "ORDER BY 2 NULLS FIRST LIMIT p_limit" in definition


def test_system_window_probe_is_invoker_only_and_not_granted_to_apps(owner_engine, engine):
    signature = (
        "lodge_private.lodge_system_window_timeseries_candidates("
        "uuid,uuid,text,text[],integer,jsonb,"
        "timestamp without time zone,timestamp without time zone,uuid)"
    )
    with owner_engine.connect() as connection:
        definer, public_execute = connection.execute(
            text("""
            SELECT p.prosecdef, EXISTS (SELECT 1 FROM aclexplode(
              coalesce(p.proacl, acldefault('f', p.proowner))) a
              WHERE a.grantee = 0 AND a.privilege_type = 'EXECUTE')
            FROM pg_proc p WHERE p.oid = to_regprocedure(:signature)
            """),
            {"signature": signature},
        ).one()
    with engine.connect() as connection:
        app_schema_usage = connection.scalar(
            text("SELECT has_schema_privilege(current_user, 'lodge_private', 'USAGE')")
        )
    assert not definer
    assert not public_execute
    assert not app_schema_usage
