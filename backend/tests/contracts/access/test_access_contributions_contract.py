"""Combining requirements is a private write operation, never a read-time join."""

import pytest
from sqlalchemy import text

pytestmark = pytest.mark.contract


def test_contribution_entry_points_cannot_elevate_the_caller(owner_engine):
    with owner_engine.connect() as connection:
        functions = connection.execute(
            text(
                "SELECT n.nspname, p.proname, p.prosecdef FROM pg_proc p "
                "JOIN pg_namespace n ON n.oid=p.pronamespace WHERE p.proname IN ("
                "'logical_access_target', 'lodge_recompute_access_requirement', "
                "'lodge_replace_access_contributions')"
            )
        ).all()
        assert len(functions) == 3
        assert all(not definer for _, _, definer in functions)
        assert not connection.scalar(
            text(
                "SELECT has_function_privilege('lodge_app', "
                "'lodge_private.logical_access_target(uuid,text,uuid)', 'EXECUTE')"
            )
        )


def test_record_reads_do_not_recompute_contributions(owner_engine):
    with owner_engine.connect() as connection:
        policies = connection.execute(
            text(
                "SELECT tablename, qual, with_check FROM pg_policies "
                "WHERE schemaname='public' AND policyname='lodge_record_access'"
            )
        ).all()
    assert policies
    for table, read, write in policies:
        for condition in (read, write):
            assert "access_requirement_contributions" not in condition, table
            assert "lodge_recompute_access_requirement" not in condition, table
