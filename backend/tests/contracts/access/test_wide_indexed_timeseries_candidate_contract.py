"""The wide candidate function is the reviewed probe with a larger bound only."""

from sqlalchemy import text


def test_wide_probe_matches_reviewed_security_definition(owner_engine):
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
              to_regprocedure('public.lodge_indexed_timeseries_candidates_wide(uuid,uuid,text,text[],integer)')
            )
        """)
        ).all()
    assert len(rows) == 2
    standard, wide = sorted(rows, key=lambda row: row.proname)
    assert standard.prosecdef and wide.prosecdef
    assert standard.provolatile == wide.provolatile == "s"
    assert standard.proconfig == wide.proconfig
    assert not standard.public_execute and not wide.public_execute
    expected = standard.pg_get_functiondef.replace(
        "lodge_indexed_timeseries_candidates(", "lodge_indexed_timeseries_candidates_wide("
    ).replace("p_limit NOT BETWEEN 1 AND 257", "p_limit NOT BETWEEN 1 AND 25001")
    assert wide.pg_get_functiondef == expected
