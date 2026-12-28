"""Every record table that has a project carries the project-read policy.

``lodge_record_access`` admits a row by tenant and access tuple. The restrictive
``lodge_project_read`` policy adds the project, so a read that reaches a project
without the application's check still returns nothing. A record table created
after revision 0818 installs it with ``project_read_policy.create_statement`` in
its own migration; this contract fails until it does. The condition must read
the caller's projects through ``ARRAY(...)``, never ``IN (SELECT ...)``, which
the planner hashes on every rescan.
"""

from __future__ import annotations

import re

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine

from backend.migrations.project_read_policy import (
    CHILD_TABLES,
    CHILD_TABLES_BY_PARENT_ARRAY,
    NULLABLE_PROJECT_TABLES,
    POLICY_NAME,
)

pytestmark = pytest.mark.integration

INPUT_TRIGGERS = {
    "project_members": {"lodge_readable_projects"},
    "group_members": {"lodge_readable_projects"},
    "project_group_members": {"lodge_readable_projects"},
    "tenant_memberships": {"lodge_readable_projects"},
    "tenant_role_grants": {"lodge_readable_projects"},
    "role_definitions": {"lodge_readable_projects"},
    "users": {
        "lodge_readable_projects_inserted",
        "lodge_readable_projects_updated",
        "lodge_readable_projects_deleted",
    },
    "projects": {"lodge_readable_projects_inserted", "lodge_readable_projects_updated"},
}


def _record_tables(engine: Engine) -> dict[str, bool | None]:
    """Each table with the record policy, mapped to whether its project column is nullable."""
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT p.tablename, c.is_nullable FROM pg_policies p "
                "LEFT JOIN information_schema.columns c ON c.table_schema = 'public' "
                "AND c.table_name = p.tablename AND c.column_name = 'project_id' "
                "WHERE p.schemaname = 'public' AND p.policyname = 'lodge_record_access'"
            )
        ).all()
    return {table: (None if nullable is None else nullable == "YES") for table, nullable in rows}


def test_every_record_table_with_a_project_has_the_project_read_policy(
    owner_engine: Engine,
) -> None:
    record_tables = _record_tables(owner_engine)
    with owner_engine.connect() as connection:
        policies = {
            row.tablename: row
            for row in connection.execute(
                text(
                    "SELECT tablename, permissive, cmd, qual, with_check FROM pg_policies "
                    "WHERE schemaname = 'public' AND policyname = :name"
                ),
                {"name": POLICY_NAME},
            )
        }
    problems: list[str] = []
    for table, nullable in sorted(record_tables.items()):
        policy = policies.get(table)
        if policy is None:
            problems.append(f"{table}: missing {POLICY_NAME}")
            continue
        if nullable is None:
            # No project column: read through the parent that has one.
            if table not in CHILD_TABLES:
                problems.append(f"{table}: record table with no project column, no parent named")
                continue
            parent = CHILD_TABLES[table][1]
            flat = " ".join((policy.qual or "").split())
            if table in CHILD_TABLES_BY_PARENT_ARRAY:
                # Uncorrelated: one InitPlan per statement, no probe per row.
                shape = f"ANY (ARRAY( SELECT parent.id FROM {parent} parent))"
                if shape not in flat:
                    problems.append(f"{table}: the policy must read {parent} ids as an array")
            elif f"FROM {parent} parent" not in flat:
                problems.append(f"{table}: the policy must probe {parent} by key")
            if re.search(r"\bIN\s*\(\s*SELECT\b", flat, re.IGNORECASE):
                problems.append(f"{table}: the policy must not use IN (SELECT ...)")
            if policy.permissive != "RESTRICTIVE" or policy.cmd != "ALL":
                problems.append(f"{table}: {POLICY_NAME} must be a restrictive policy for ALL")
            continue
        if policy.permissive != "RESTRICTIVE" or policy.cmd != "ALL":
            problems.append(f"{table}: {POLICY_NAME} must be a restrictive policy for ALL")
        if nullable != (table in NULLABLE_PROJECT_TABLES):
            problems.append(f"{table}: nullable project column disagrees with the policy helper")
        for expression in (policy.qual, policy.with_check):
            flat = " ".join(expression.split())
            if "principal_readable_projects" not in flat or "ANY (ARRAY(" not in flat:
                problems.append(f"{table}: the policy must read projects through ANY (ARRAY(...))")
            if re.search(r"\bIN\s*\(\s*SELECT\b", flat, re.IGNORECASE):
                problems.append(f"{table}: the policy must not use IN (SELECT ...)")
            if ("project_id IS NULL" in flat) != (table in NULLABLE_PROJECT_TABLES):
                problems.append(f"{table}: NULL project handling disagrees with the helper")
    stale = sorted(set(CHILD_TABLES) - set(record_tables))
    problems.extend(f"{table}: classified but no longer a record table" for table in stale)
    assert not problems, "\n".join(problems)


def test_the_readable_projects_table_is_private_and_indexed_for_the_policys_lookup(
    owner_engine: Engine,
) -> None:
    with owner_engine.connect() as connection:
        policies = {
            (name, cmd, permissive)
            for name, cmd, permissive in connection.execute(
                text(
                    "SELECT policyname, cmd, permissive FROM pg_policies "
                    "WHERE schemaname = 'public' AND tablename = 'principal_readable_projects'"
                )
            )
        }
        security = connection.execute(
            text(
                "SELECT relrowsecurity FROM pg_class "
                "WHERE oid = 'public.principal_readable_projects'::regclass"
            )
        ).scalar_one()
        primary_key = connection.execute(
            text(
                "SELECT array_agg(a.attname::text ORDER BY k.ord) FROM pg_index i "
                "CROSS JOIN LATERAL unnest(i.indkey) WITH ORDINALITY k(attnum, ord) "
                "JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = k.attnum "
                "WHERE i.indrelid = 'public.principal_readable_projects'::regclass "
                "AND i.indisprimary"
            )
        ).scalar_one()
        project_index = connection.execute(
            text(
                "SELECT count(*) FROM pg_indexes WHERE schemaname = 'public' "
                "AND tablename = 'principal_readable_projects' "
                "AND indexdef LIKE '%(project_id)%'"
            )
        ).scalar_one()
    assert security
    assert primary_key == ["principal_kind", "principal_id", "project_id"]
    assert project_index == 1
    assert ("lodge_access_no_insert", "INSERT", "RESTRICTIVE") in policies
    assert ("lodge_access_no_update", "UPDATE", "RESTRICTIVE") in policies
    assert ("lodge_access_no_delete", "DELETE", "RESTRICTIVE") in policies
    assert ("lodge_access_self", "SELECT", "RESTRICTIVE") in policies
    assert ("lodge_tenant_isolation", "ALL", "PERMISSIVE") in policies


def test_every_input_of_project_read_keeps_the_table_current(owner_engine: Engine) -> None:
    with owner_engine.connect() as connection:
        present: dict[str, set[str]] = {}
        for table, name in connection.execute(
            text(
                "SELECT c.relname, t.tgname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
                "WHERE NOT t.tgisinternal AND t.tgname LIKE 'lodge_readable_projects%'"
            )
        ):
            present.setdefault(table, set()).add(name)
    assert present == INPUT_TRIGGERS
