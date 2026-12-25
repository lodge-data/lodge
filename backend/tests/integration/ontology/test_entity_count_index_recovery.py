"""Interrupted online count-index replacements keep valid coverage and recover."""

import importlib
import uuid

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import IntegrityError

from backend.core.db.migration_timeouts import install_migration_timeouts
from backend.migrations import concurrent_indexes


@pytest.mark.parametrize("interruption", ["invalid_replacement", "after_build", "after_drop"])
def test_count_index_replacement_recovers(owner_engine, monkeypatch, interruption):
    migration = importlib.import_module(
        "backend.migrations.versions.0690b_entity_access_count_cover"
    )
    schema = f"count_index_{uuid.uuid4().hex}"
    index = "ix_entities_active_branch_type"
    replacement = index + "_replacement"
    observed = []
    migration_engine = create_engine(owner_engine.url)
    install_migration_timeouts(migration_engine)

    def observe(_connection, cursor, statement, _parameters, _context, _many):
        if "INDEX CONCURRENTLY" in statement.upper():
            cursor.execute("SHOW lock_timeout")
            observed.append((statement, cursor.fetchone()[0]))

    try:
        with migration_engine.connect() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            connection.execute(text(f'SET search_path TO "{schema}"'))
            connection.execute(
                text(
                    "CREATE TABLE entities (id uuid, project_id uuid, "
                    "project_branch_id uuid, entity_type text, tenant_id uuid, "
                    "valid_from timestamptz, updated_at timestamptz, archived_at timestamptz, "
                    "access_tuple_id uuid)"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO entities(id,entity_type) "
                    "SELECT gen_random_uuid(),'person' FROM generate_series(1,2)"
                )
            )
            connection.execute(
                text(
                    f"CREATE INDEX {index} ON entities "
                    "(project_id,project_branch_id,entity_type) "
                    "INCLUDE(tenant_id,valid_from,updated_at,id) WHERE archived_at IS NULL"
                )
            )
            connection.commit()
            if interruption == "invalid_replacement":
                with connection.execution_options(isolation_level="AUTOCOMMIT"):
                    with pytest.raises(IntegrityError):
                        connection.execute(
                            text(
                                f"CREATE UNIQUE INDEX CONCURRENTLY {replacement} "
                                "ON entities(entity_type)"
                            )
                        )
        with migration_engine.connect() as connection:
            connection.execute(text(f'SET search_path TO "{schema}"'))
            connection.commit()
            context = MigrationContext.configure(connection)
            operations = Operations(context)
            monkeypatch.setattr(migration, "op", operations)
            event.listen(connection, "after_cursor_execute", observe)
            if interruption in {"after_build", "after_drop"}:
                with monkeypatch.context() as interrupted:
                    if interruption == "after_build":
                        real_drop = concurrent_indexes.drop_index_concurrently

                        def stop_before_drop(*args, **kwargs):
                            if args[1] == index:
                                raise RuntimeError("injected interruption")
                            return real_drop(*args, **kwargs)

                        interrupted.setattr(
                            concurrent_indexes, "drop_index_concurrently", stop_before_drop
                        )
                    else:
                        real_execute = operations.execute

                        def stop_before_rename(statement, *args, **kwargs):
                            if str(statement).startswith("ALTER INDEX"):
                                raise RuntimeError("injected interruption")
                            return real_execute(statement, *args, **kwargs)

                        interrupted.setattr(operations, "execute", stop_before_rename)
                    with pytest.raises(RuntimeError, match="injected interruption"):
                        with context.begin_transaction():
                            migration.upgrade()
                connection.rollback()
                assert (
                    connection.scalar(
                        text("SELECT indisvalid FROM pg_index WHERE indexrelid=to_regclass(:name)"),
                        {"name": replacement},
                    )
                    is True
                )
                if interruption == "after_build":
                    assert (
                        connection.scalar(
                            text(
                                "SELECT indisvalid FROM pg_index "
                                "WHERE indexrelid=to_regclass(:name)"
                            ),
                            {"name": index},
                        )
                        is True
                    )
                else:
                    assert (
                        connection.scalar(text("SELECT to_regclass(:name)"), {"name": index})
                        is None
                    )
                connection.commit()
            with context.begin_transaction():
                migration.upgrade()
            state = connection.execute(
                text(
                    "SELECT indexrelid,indisvalid,indisready,"
                    "pg_get_indexdef(indexrelid) FROM pg_index WHERE indexrelid=to_regclass(:name)"
                ),
                {"name": index},
            ).one()
            assert state.indisvalid and state.indisready
            definition = state.pg_get_indexdef.lower()
            assert "(project_id, project_branch_id, entity_type)" in definition
            assert "include (tenant_id, valid_from, updated_at, id, access_tuple_id)" in definition
            assert "where (archived_at is null)" in definition
            assert connection.scalar(text("SELECT count(*) FROM entities")) == 2
            connection.commit()
            with context.begin_transaction():
                migration.upgrade()
            assert (
                connection.scalar(text("SELECT to_regclass(:name)::oid"), {"name": index})
                == state.indexrelid
            )
            assert all(timeout == "15min" for sql, timeout in observed if sql.startswith("CREATE"))
            assert all(timeout == "5s" for sql, timeout in observed if sql.startswith("DROP"))
            assert (
                connection.scalar(text("SELECT to_regclass(:name)"), {"name": replacement}) is None
            )
            connection.rollback()
            connection.execute(text("RESET search_path"))
            connection.commit()
    finally:
        with migration_engine.begin() as connection:
            connection.execute(text("RESET search_path"))
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        migration_engine.dispose()
