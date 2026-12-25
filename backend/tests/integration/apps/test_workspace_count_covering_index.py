"""Native proof that count indexes cover the access-policy predicate."""

import importlib
import json
import time
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import event, text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.assets import AssetKind, count_project_assets
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.data_access import access_fixture as access_fixture


def _nodes(node):
    yield node
    for child in node.get("Plans", []):
        yield from _nodes(child)


def test_access_column_covering_index_avoids_heap_count_scans(owner_engine, engine, access_fixture):
    fixture = access_fixture
    migration = importlib.import_module(
        "backend.migrations.versions.0690b_entity_access_count_cover"
    )

    def migrate(function):
        with owner_engine.connect() as connection:
            context = MigrationContext.configure(connection)
            migration.op = Operations(context)
            with context.begin_transaction():
                function()

    with owner_engine.begin() as connection:
        connection.execute(
            text("""
                INSERT INTO entities(id, project_id, tenant_id, entity_type,
                    canonical_name, aliases, properties, mention_count,
                    source_documents, context_summary, created_at, updated_at, review_status)
                SELECT gen_random_uuid(), :project, :tenant, 'person',
                    'Count probe ' || n, '{}'::text[], jsonb_build_object('sequence',n), 1,
                    '{}'::text[],
                    (SELECT string_agg(md5((n * 97 + z)::text), '')
                     FROM generate_series(1, 32) z), now(), now(), 'accepted'
                FROM generate_series(1, 30000) n
            """),
            {"project": fixture.project, "tenant": fixture.tenant},
        )
    with Session(owner_engine) as session:
        hidden = intern_requirements(
            session,
            fixture.project,
            AccessRequirements(
                frozenset({ScopeRequirement(fixture.dimension, frozenset({fixture.first}))})
            ),
        )
        session.execute(
            text(
                "UPDATE entities SET own_access_tuple_id=:tuple WHERE project_id=:project "
                "AND (properties->>'sequence')::integer<=1000"
            ),
            {"tuple": hidden, "project": fixture.project},
        )
        session.execute(
            text(
                "UPDATE entities SET archived_at=now() WHERE project_id=:project "
                "AND (properties->>'sequence')::integer>29900"
            ),
            {"project": fixture.project},
        )
        session.commit()
    with owner_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        connection.execute(text("VACUUM (ANALYZE) entities"))

    def measure():
        with (
            tenant_scope(fixture.tenant),
            principal_scope(fixture.principal),
            Session(engine) as session,
        ):
            captured = []
            connection = session.connection()

            def capture(_connection, _cursor, statement, parameters, _context, _many):
                if "count(" in statement.lower() and "entities" in statement:
                    captured.append((statement, parameters))

            event.listen(connection, "before_cursor_execute", capture)
            started = time.perf_counter()
            try:
                count = count_project_assets(session, fixture.project, kinds=[AssetKind.ENTITY])
            finally:
                event.remove(connection, "before_cursor_execute", capture)
            elapsed = 1000 * (time.perf_counter() - started)
            assert count == 28900
            statement, parameters = captured[-1]
            plan = connection.exec_driver_sql(
                "EXPLAIN (ANALYZE, BUFFERS, VERBOSE, FORMAT JSON) " + statement, parameters
            ).scalar_one()[0]
            return {"count": count, "ms": elapsed, "plan": plan}

    try:
        migrate(migration.downgrade)
        before = measure()
        migrate(migration.upgrade)
        after = measure()
        Path("/tmp/lodge-native-count-covering-index.json").write_text(
            json.dumps(
                {
                    "rows": 30000,
                    "visible": 28900,
                    "before": before,
                    "after": after,
                },
                indent=2,
                default=str,
            )
        )
        scans = [
            node
            for node in _nodes(after["plan"]["Plan"])
            if node.get("Relation Name") == "entities"
        ]
        executed = [node for node in scans if node["Actual Loops"] > 0]
        assert executed
        assert all(node["Node Type"] == "Index Only Scan" for node in executed), executed
        assert all(node["Heap Fetches"] == 0 for node in executed), executed
    finally:
        migrate(migration.upgrade)
