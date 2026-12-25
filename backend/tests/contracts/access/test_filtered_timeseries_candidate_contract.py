"""The filtered probe keeps the reviewed candidate guard and source predicates."""

from sqlalchemy import text


def test_filtered_probe_keeps_reviewed_policy_guards(owner_engine):
    with owner_engine.connect() as connection:
        rows = connection.execute(
            text("""
            SELECT p.proname, p.prosecdef, p.provolatile, p.proconfig,
                   pg_get_functiondef(p.oid),
                   EXISTS (SELECT 1 FROM aclexplode(
                     coalesce(p.proacl, acldefault('f', p.proowner))) a
                     WHERE a.grantee = 0 AND a.privilege_type = 'EXECUTE') AS public_execute
            FROM pg_proc p WHERE p.oid IN (
              to_regprocedure('public.lodge_indexed_timeseries_candidates(uuid,uuid,text,text[],integer)'),
              to_regprocedure('public.lodge_filtered_timeseries_candidates(uuid,uuid,text,text[],integer,jsonb)')
            )
        """)
        ).all()
    assert len(rows) == 2
    filtered, standard = sorted(rows, key=lambda row: row.proname)
    assert standard.prosecdef and filtered.prosecdef
    assert standard.provolatile == filtered.provolatile == "s"
    assert standard.proconfig == filtered.proconfig
    assert not standard.public_execute and not filtered.public_execute
    original = standard.pg_get_functiondef
    actual = filtered.pg_get_functiondef
    guard = original.split("    -- Do not acquire locks", 1)[1].split(
        "    RETURN QUERY\n      SELECT true", 1
    )[0]
    assert guard in actual
    seed = original.split("      SELECT true, cache.source_ref_id", 1)[1].split(
        "      LIMIT p_limit;", 1
    )[0]
    single_hidden = """        AND NOT EXISTS (
            SELECT 1 FROM public.lodge_hidden_properties('entity', ARRAY[cache.entity_id]) hidden
            WHERE hidden.property_name = cache.property_name)
"""
    assert single_hidden in seed
    assert seed.replace(single_hidden, "").rstrip() in actual
    for required in (
        "seed_hidden AS MATERIALIZED",
        "hidden.target_id = raw.entity_id",
        "hidden.property_name = raw.property_name",
        "hidden.target_id = matched.entity_id",
        "hidden.property_name = matched.key",
        "cache.property_name = filter.key",
        "cache.value_string && filter.values",
        "cache.tenant_id = tenant",
        "matched.entity_id <> ALL",
        "matched.access_tuple_id IS NOT NULL AND NOT EXISTS",
        "HAVING count(DISTINCT matches.key) = (SELECT count(*) FROM required_filters)",
        "HAVING bool_and(checked.is_denied)",
        "proc.prosecdef AND proc.provolatile",
        "93a902f2e3aeb070a1a1416673bdf64683fd7fc28ec5cc67be6737afd90fd934",
        "count(*) > 100000 FROM seed_raw",
        "HAVING count(*) > 100000",
        "SELECT false, NULL::uuid FROM overflow WHERE overflow.exceeded",
        "jsonb_array_length(f.value) NOT BETWEEN 1 AND 2500",
        "p_limit NOT BETWEEN 1 AND 25001",
    ):
        assert required in actual
