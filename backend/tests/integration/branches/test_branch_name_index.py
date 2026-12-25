"""Exact branch-name checks use a project-local index, with online migration proof."""

import importlib
import uuid
from types import SimpleNamespace

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from backend.core.db.owner_operations import analyze_table
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch
from backend.modules.project_branches.branch_conflicts import name_conflicts


def _nodes(plan):
    yield plan
    for child in plan.get("Plans", []):
        yield from _nodes(child)


def test_actual_batched_name_check_uses_exact_index(db_session, project):
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Names")
    db_session.add(branch)
    db_session.flush()
    connection = db_session.connection()
    rows = [
        {
            "id": uuid.uuid4(),
            "project_id": project.id,
            "tenant_id": project.tenant_id,
            "canonical_name": f"Shared prefix person {i}",
            "entity_type": "person",
            "project_branch_id": None,
        }
        for i in range(20_000)
    ]
    connection.execute(sa.insert(Entity.__table__), rows)
    copies = [dict(row, id=uuid.uuid4(), project_branch_id=branch.id) for row in rows[:1000]]
    connection.execute(sa.insert(Entity.__table__), copies)
    analyze_table(connection, "entities")
    entries = [
        SimpleNamespace(
            resource_kind="entity", resource_id=copy["id"], logical_resource_id=main["id"]
        )
        for copy, main in zip(copies, rows)
    ]
    captured = []

    def capture(_conn, _cursor, statement, parameters, _context, _many):
        if (
            statement.startswith("SELECT entities.id, entities.canonical_name")
            and "entities.canonical_name IN" in statement
        ):
            captured.append((statement, parameters))

    sa.event.listen(connection, "before_cursor_execute", capture)
    try:
        with project_branch_scope(branch.id):
            assert (
                name_conflicts(db_session, branch, entries, {"entity": (Entity, "canonical_name")})
                == []
            )
    finally:
        sa.event.remove(connection, "before_cursor_execute", capture)
    # One read for the rows labelled Main and one for the branches merged into it.
    assert len(captured) == 2
    # 20,000 rows fit in few enough pages to scan; a real project's do not.
    connection.exec_driver_sql("SET LOCAL enable_seqscan = off")
    plan, merged = (
        connection.exec_driver_sql(
            "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, parameters
        ).scalar_one()[0]
        for sql, parameters in captured
    )
    assert merged["Plan"]["Actual Rows"] == 0
    assert any(n.get("Index Name") == "ix_entities_main_active_name" for n in _nodes(plan["Plan"]))
    assert plan["Plan"]["Actual Rows"] == 1000
    print("actual 1000-name check execution_ms", plan["Execution Time"])


def test_name_index_migration_retry_scope_and_downgrade(engine, monkeypatch):
    migration = importlib.import_module("backend.migrations.versions.0582_main_entity_name_index")
    index = next(i for i in Entity.__table__.indexes if i.name == migration._INDEX)
    assert [c.name for c in index.columns] == ["project_id", "canonical_name"]
    isolated = sa.create_engine(engine.url)
    schema = f"branch_names_{uuid.uuid4().hex}"
    project_id = uuid.uuid4()
    query = sa.text(
        "SELECT id, canonical_name FROM entities WHERE project_id=:project "
        "AND project_branch_id IS NULL AND archived_at IS NULL "
        "AND canonical_name=ANY(CAST(:names AS text[])) ORDER BY canonical_name, id"
    )
    try:
        with isolated.connect() as connection:
            connection.execute(sa.text(f'CREATE SCHEMA "{schema}"'))
            connection.execute(sa.text(f'SET search_path TO "{schema}"'))
            connection.execute(
                sa.text(
                    "CREATE TABLE entities (id uuid PRIMARY KEY, project_id uuid, "
                    "canonical_name varchar(512), project_branch_id uuid, archived_at timestamptz)"
                )
            )
            maximum_name = "".join(chr(0x10000 + i) for i in range(512))
            names = ["Exact", "exact", " Exact ", "", "Ångström", maximum_name]
            for name in names:
                for project_value, branch_value, archived in [
                    (project_id, None, False),
                    (project_id, None, False),  # Duplicate names remain legal.
                    (uuid.uuid4(), None, False),
                    (project_id, uuid.uuid4(), False),
                    (project_id, None, True),
                ]:
                    connection.execute(
                        sa.text(
                            "INSERT INTO entities VALUES (:id,:project,:name,:branch,"
                            "CASE WHEN :archived THEN now() ELSE NULL END)"
                        ),
                        dict(
                            id=uuid.uuid4(),
                            project=project_value,
                            name=name,
                            branch=branch_value,
                            archived=archived,
                        ),
                    )
            params = dict(project=project_id, names=["Exact", "Ångström", maximum_name])
            before = connection.execute(query, params).all()
            assert len(before) == 6
            # A stale differently shaped named index must not pass IF NOT EXISTS.
            connection.execute(sa.text(f"CREATE INDEX {migration._INDEX} ON entities (project_id)"))
            connection.commit()
            context = MigrationContext.configure(connection)
            monkeypatch.setattr(migration, "op", Operations(context))
            with context.begin_transaction():
                migration.upgrade()
            with context.begin_transaction():
                migration.upgrade()
            assert connection.execute(query, params).all() == before
            assert connection.execute(
                sa.text("SELECT indisvalid FROM pg_index WHERE indexrelid=to_regclass(:name)"),
                {"name": migration._INDEX},
            ).scalar_one()
            definition = (
                connection.execute(
                    sa.text("SELECT pg_get_indexdef(to_regclass(:name))"),
                    {"name": migration._INDEX},
                )
                .scalar_one()
                .lower()
            )
            assert all(
                fragment in definition
                for fragment in (
                    "using btree (project_id, canonical_name)",
                    "where ((archived_at is null) and (project_branch_id is null))",
                )
            )
            connection.commit()
            with context.begin_transaction():
                migration.downgrade()
            assert (
                connection.execute(
                    sa.text("SELECT to_regclass(:name)"), {"name": migration._INDEX}
                ).scalar_one()
                is None
            )
            assert connection.execute(query, params).all() == before
            assert connection.execute(sa.text("SELECT count(*) FROM entities")).scalar_one() == 30
    finally:
        with isolated.begin() as connection:
            connection.execute(sa.text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        isolated.dispose()
