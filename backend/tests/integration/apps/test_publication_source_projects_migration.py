"""Revision 0824 round trip: up, down and up again leave the same schema.

Starts a disposable database at 0823a, where the policy names no source projects,
moves to 0824 and back. The record policies, the four timeseries probes that
repeat them and the guard that pins their digest must each be exactly what 0823a
left after the downgrade, and exactly what the first upgrade produced after the
second.
"""

from __future__ import annotations

from typing import Any

from alembic import command
from sqlalchemy import text
from sqlalchemy.engine import Engine

from backend.migrations import project_read_policy
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.historical_access import at_access_revision, migration_config

_PROBES = (
    "public.lodge_indexed_timeseries_candidates(uuid,uuid,text,text[],integer)",
    "public.lodge_indexed_timeseries_candidates_wide(uuid,uuid,text,text[],integer)",
    "public.lodge_filtered_timeseries_candidates(uuid,uuid,text,text[],integer,jsonb)",
    "public.lodge_window_timeseries_candidates(uuid,uuid,text,text[],integer,jsonb,"
    "timestamp without time zone,timestamp without time zone)",
)
_GUARD = "lodge_private.indexed_timeseries_policy_valid()"
# The digest the guard pins: the policies of the tables the probes repeat by hand.
_DIGEST = (
    "SELECT encode(public.digest(convert_to(string_agg(concat_ws('|',tablename,policyname,"
    "permissive,roles::text,cmd,coalesce(qual,''),coalesce(with_check,'')), E'\\n' "
    "ORDER BY tablename,policyname),'UTF8'),'sha256'),'hex') FROM pg_policies "
    "WHERE schemaname='public' AND tablename IN ('entity_timeseries_cache',"
    "'entity_timeseries_source_refs','principal_visible_tuples','projects') "
    "AND cmd IN ('SELECT','ALL')"
)


def _snapshot(engine: Engine) -> dict[str, Any]:
    with engine.connect() as connection:
        policies = {
            row.tablename: (row.qual, row.with_check)
            for row in connection.execute(
                text(
                    "SELECT tablename, qual, with_check FROM pg_policies "
                    "WHERE schemaname = 'public' AND policyname = 'lodge_project_read'"
                )
            )
        }
        definitions = {
            signature: connection.execute(
                text("SELECT pg_get_functiondef(to_regprocedure(:s))"), {"s": signature}
            ).scalar()
            for signature in (*_PROBES, _GUARD)
        }
        return {
            "policies": policies,
            "definitions": definitions,
            "digest": connection.execute(text(_DIGEST)).scalar(),
            "function": connection.execute(
                text("SELECT to_regprocedure('public.lodge_viewer_source_projects()') IS NOT NULL")
            ).scalar(),
            "table": connection.execute(
                text("SELECT to_regclass('public.publication_source_projects') IS NOT NULL")
            ).scalar(),
        }


@at_access_revision("0823a")
def test_the_migration_round_trips(engine: Engine, owner_engine: Engine, access_fixture) -> None:
    config = migration_config(owner_engine)
    before = _snapshot(owner_engine)
    assert before["function"] is False and before["table"] is False
    assert before["digest"] in before["definitions"][_GUARD]

    command.upgrade(config, "0824")
    after = _snapshot(owner_engine)
    assert after["function"] is True and after["table"] is True
    assert after["digest"] in after["definitions"][_GUARD], "the guard pins the live policies"
    record_tables = [
        table
        for table in project_read_policy.RECORD_TABLES
        if table not in project_read_policy.CHILD_TABLES
    ]
    for table in record_tables:
        qual, check = after["policies"][table]
        assert "lodge_viewer_source_projects" in qual and "lodge_viewer_source_projects" in check
        assert " IS TRUE" in qual
    for table in project_read_policy.CHILD_TABLES:
        assert "lodge_viewer_source_projects" not in after["policies"][table][0]
    for signature in _PROBES:
        assert "lodge_viewer_source_projects" in after["definitions"][signature], signature
    assert after["policies"].keys() == before["policies"].keys()

    command.downgrade(config, "0823a")
    assert _snapshot(owner_engine) == before

    command.upgrade(config, "0824")
    assert _snapshot(owner_engine) == after
