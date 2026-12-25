"""Online index expansion retains old coverage and serves source counters."""

import importlib
import uuid

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text


def _scans(plan):
    if "Scan" in plan["Node Type"]:
        yield plan
    for child in plan.get("Plans", []):
        yield from _scans(child)


def test_freshness_indexes_upgrade_retry_downgrade(engine, monkeypatch):
    migration = importlib.import_module(
        "backend.migrations.versions.0547_relationship_freshness_covers"
    )
    isolated = create_engine(engine.url)
    schema = f"freshness_{uuid.uuid4().hex}"
    tenant, project, branch = (uuid.uuid4() for _ in range(3))
    try:
        with isolated.connect() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            connection.execute(text(f'SET search_path TO "{schema}"'))
            for name, table, columns, previous, _added in migration._INDEXES:
                connection.execute(
                    text(f"""CREATE TABLE {table} (
                    project_id uuid, tenant_id uuid, project_branch_id uuid,
                    updated_at timestamptz, entity_id uuid, relationship_id uuid,
                    error text, branch_id uuid, resource_kind text, payload text)""")
                )
                connection.execute(
                    text(f"""INSERT INTO {table}
                    SELECT :project,:tenant,:branch,now(),gen_random_uuid(),NULL,
                           NULL,:branch,'relationship',repeat('x',1000)
                    FROM generate_series(1,20000)"""),
                    {"project": project, "tenant": tenant, "branch": branch},
                )
                include = f" INCLUDE ({', '.join(previous)})" if previous else ""
                connection.execute(
                    text(f"CREATE INDEX {name} ON {table} ({', '.join(columns)}){include}")
                )
            connection.commit()
            context = MigrationContext.configure(connection)
            monkeypatch.setattr(migration, "op", Operations(context))
            for _ in range(2):
                with context.begin_transaction():
                    migration.upgrade()
            with isolated.connect().execution_options(isolation_level="AUTOCOMMIT") as vacuum:
                for _name, table, *_rest in migration._INDEXES:
                    vacuum.execute(text(f'VACUUM ANALYZE "{schema}".{table}'))
            for name, table, _columns, previous, added in migration._INDEXES:
                branch_filter = (
                    "(project_branch_id IS NULL OR project_branch_id=:branch)"
                    if table == "entity_tabular_contributions"
                    else "branch_id=:branch AND resource_kind='relationship'"
                )
                query = (
                    f"SELECT count(*),max(updated_at) FROM {table} "
                    f"WHERE project_id=:project AND tenant_id=:tenant AND {branch_filter}"
                )
                params = {"project": project, "tenant": tenant, "branch": branch}
                plan = connection.execute(
                    text("EXPLAIN (FORMAT JSON) " + query), params
                ).scalar_one()[0]["Plan"]
                scans = list(_scans(plan))
                assert scans and all(scan["Node Type"] == "Index Only Scan" for scan in scans)
                assert all(scan["Index Name"] == name for scan in scans)
                assert connection.execute(text(query), params).one()[0] == 20000
                definition = connection.execute(
                    text("SELECT pg_get_indexdef(to_regclass(:name))"), {"name": name}
                ).scalar_one()
                assert f"INCLUDE ({', '.join(previous + added)})" in definition
            connection.commit()
            with context.begin_transaction():
                migration.downgrade()
            for name, _table, _columns, previous, _added in migration._INDEXES:
                definition = connection.execute(
                    text("SELECT pg_get_indexdef(to_regclass(:name))"), {"name": name}
                ).scalar_one()
                assert (
                    (f"INCLUDE ({', '.join(previous)})" in definition)
                    if previous
                    else "INCLUDE" not in definition
                )
    finally:
        with isolated.begin() as connection:
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        isolated.dispose()
