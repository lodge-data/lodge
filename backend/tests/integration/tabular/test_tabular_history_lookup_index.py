"""The legacy history index covers old rows and recovers interrupted builds."""

import importlib
import uuid

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError


@pytest.mark.parametrize("interrupted", [False, True])
def test_history_index_lookup_and_migration_retry(owner_engine, monkeypatch, interrupted):
    migration = importlib.import_module(
        "backend.migrations.versions.0837_tabular_history_lookup_index"
    )
    schema = f"history_idx_{uuid.uuid4().hex}"
    name = "ix_entities_legacy_tabular_history"
    with owner_engine.connect() as connection:
        try:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            connection.execute(text(f'SET search_path TO "{schema}"'))
            connection.execute(
                text(
                    "CREATE TABLE entities (project_id uuid, tenant_id uuid, properties jsonb, "
                    "archived_at timestamptz)"
                )
            )
            connection.execute(
                text("""
                INSERT INTO entities
                SELECT '11111111-1111-1111-1111-111111111111'::uuid,
                    '22222222-2222-2222-2222-222222222222'::uuid,
                    CASE WHEN n % 100 = 0
                         THEN jsonb_build_object(
                             '_tabular', jsonb_build_object('datatable_id', n::text))
                         ELSE '{}'::jsonb END,
                    CASE WHEN n % 200 = 0 THEN now() ELSE NULL END
                FROM generate_series(1, 10000) n
            """)
            )
            connection.execute(
                text("""
                    INSERT INTO entities VALUES
                    ('11111111-1111-1111-1111-111111111111', NULL,
                     '{"_tabular": {"datatable_id": "legacy-null-tenant"}}'::jsonb, now())
                """)
            )
            connection.commit()
            if interrupted:
                with owner_engine.connect().execution_options(
                    isolation_level="AUTOCOMMIT"
                ) as broken:
                    broken.execute(text(f'SET search_path TO "{schema}"'))
                    with pytest.raises(IntegrityError):
                        broken.execute(
                            text(
                                f"CREATE UNIQUE INDEX CONCURRENTLY {name} ON entities (project_id)"
                            )
                        )
                    broken.execute(text("RESET search_path"))
            context = MigrationContext.configure(connection)
            monkeypatch.setattr(migration, "op", Operations(context))
            with context.begin_transaction():
                migration.upgrade()
            connection.execute(text("ANALYZE entities"))
            query = """SELECT 1 FROM entities
                WHERE project_id = :project
                  AND ((:tenant IS NULL AND tenant_id IS NULL) OR tenant_id = :tenant)
                  AND properties->'_tabular'->>'datatable_id' = :table_id LIMIT 1"""
            params = {
                "project": uuid.UUID("11111111-1111-1111-1111-111111111111"),
                "tenant": uuid.UUID("22222222-2222-2222-2222-222222222222"),
                "table_id": "200",
            }
            plan = "\n".join(row[0] for row in connection.execute(text("EXPLAIN " + query), params))
            assert name in plan
            assert connection.execute(text(query), params).first() is not None  # archived
            assert connection.execute(text(query), {**params, "table_id": "201"}).first() is None
            assert (
                connection.execute(text(query), {**params, "project": uuid.uuid4()}).first() is None
            )
            assert (
                connection.execute(text(query), {**params, "tenant": uuid.uuid4()}).first() is None
            )
            assert (
                connection.execute(
                    text(query), {**params, "tenant": None, "table_id": "legacy-null-tenant"}
                ).first()
                is not None
            )
            connection.commit()
            with context.begin_transaction():
                migration.upgrade()
            with context.begin_transaction():
                migration.downgrade()
            assert connection.scalar(text("SELECT to_regclass(:name)"), {"name": name}) is None
            connection.commit()
        finally:
            connection.rollback()
            connection.execute(text("RESET search_path"))
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            connection.commit()
