"""Every tenant table is policed by row-level security or exempt for a stated reason.

A new table with a ``tenant_id`` column must either get the tenant policies in
the migration that creates it (``backend.core.db.tenant_policies.
install_statements``) or be added to ``EXEMPT_TABLES`` / ``CATALOG_TABLES``
with its reason. A table policed for reads must not gain an index that row
security would bar from use; such a table is re-policed for writes only.
"""

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine

from backend.core.db.tenant_policies import (
    CATALOG_SHARED_WRITE_TABLES,
    CATALOG_TABLES,
    EXEMPT_TABLES,
    POLICY_NAME,
    SECURITY_INVOKER_VIEWS,
    WRITE_DELETE_POLICY_NAME,
    WRITE_INSERT_POLICY_NAME,
    WRITE_READ_POLICY_NAME,
    WRITE_UPDATE_POLICY_NAME,
    policed,
    tenant_tables,
)
from backend.core.middleware.tenant_context import tenant_scope
from backend.tests.support.test_database import TEST_ONLY_TABLES

pytestmark = pytest.mark.integration

_WRITE_POLICIES = {
    WRITE_READ_POLICY_NAME,
    WRITE_INSERT_POLICY_NAME,
    WRITE_UPDATE_POLICY_NAME,
    WRITE_DELETE_POLICY_NAME,
}


def _state(owner_engine: Engine):
    with owner_engine.connect() as conn:
        tables = [table for table in tenant_tables(conn) if table.name not in TEST_ONLY_TABLES]
        row_security = {
            row[0]
            for row in conn.execute(
                text(
                    "SELECT c.relname FROM pg_class c "
                    "JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = 'public' AND c.relrowsecurity"
                )
            )
        }
        policies: dict[str, set[str]] = {}
        for table, name in conn.execute(
            text("SELECT tablename, policyname FROM pg_policies WHERE schemaname = 'public'")
        ):
            policies.setdefault(table, set()).add(name)
    return tables, row_security, policies


def test_every_tenant_table_is_policed_in_the_right_tier(owner_engine: Engine) -> None:
    tables, row_security, policies = _state(owner_engine)
    problems: list[str] = []
    for table in tables:
        names = policies.get(table.name, set())
        if table.kind == "exempt":
            if table.name in row_security:
                problems.append(f"{table.name}: exempt but row security is on")
            continue
        if table.name not in row_security:
            problems.append(f"{table.name}: row security is off")
        elif table.reads_policed and POLICY_NAME not in names:
            problems.append(f"{table.name}: missing the {POLICY_NAME} policy")
        elif not table.reads_policed and POLICY_NAME in names:
            problems.append(
                f"{table.name}: policed for reads, but row security would bar its "
                f"indexes {list(table.read_blockers)}; re-police it for writes only"
            )
        elif not table.reads_policed and not _WRITE_POLICIES <= names:
            problems.append(f"{table.name}: missing write policies {_WRITE_POLICIES - names}")
    assert not problems, "\n".join(problems)


def test_classified_tables_exist(owner_engine: Engine) -> None:
    tables, _, _ = _state(owner_engine)
    names = {table.name for table in tables}
    stale = sorted((set(EXEMPT_TABLES) | set(CATALOG_TABLES)) - names)
    assert not stale, f"classified tables with no tenant_id column: {stale}"
    assert CATALOG_SHARED_WRITE_TABLES <= set(CATALOG_TABLES)


def test_the_resolution_and_search_tables_keep_their_indexes(owner_engine: Engine) -> None:
    tables = {table.name: table for table in _state(owner_engine)[0]}
    for name in ("entities", "entity_search_terms", "ontology_property_values"):
        assert not tables[name].reads_policed, f"{name} must be policed for writes only"


def test_policed_views_run_as_the_caller(owner_engine: Engine) -> None:
    with owner_engine.connect() as conn:
        options = dict(
            conn.execute(
                text(
                    "SELECT c.relname, coalesce(array_to_string(c.reloptions, ','), '') "
                    "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = 'public' AND c.relname = ANY(:views)"
                ),
                {"views": list(SECURITY_INVOKER_VIEWS)},
            ).all()
        )
    assert set(options) == set(SECURITY_INVOKER_VIEWS)
    assert all("security_invoker=true" in value for value in options.values()), options


def test_policies_never_make_the_planner_hash_a_subplan(
    engine: Engine, owner_engine: Engine
) -> None:
    """Policies reach the caller's projects through an InitPlan (see CALLER_PROJECT_MATCH_SQL)."""

    with owner_engine.connect() as conn:
        project_tables = [
            table.name
            for table in policed(tenant_tables(conn))
            if table.kind == "project" and table.name not in TEST_ONLY_TABLES
        ]
    assert project_tables
    with engine.connect() as conn, tenant_scope(uuid.uuid4()):
        hashed = [
            name
            for name in project_tables
            if "hashed SubPlan"
            in json.dumps(conn.execute(text(f"EXPLAIN (FORMAT JSON) DELETE FROM {name}")).scalar())
        ]
    assert not hashed, f"policies that hash a subplan: {hashed}"
