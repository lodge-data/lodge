"""Savepoint rollback must invalidate only uncertain temporary-table state."""

from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Connection
from sqlalchemy.pool import NullPool
from sqlmodel import Session

from backend.core.io.postgres_staging import ensure_reusable_copy_stage
from backend.modules.ontology.tabular_mapping.materialization.existing_entity_updates import (
    _ensure_scratch_tables,
)

pytestmark = pytest.mark.integration


@contextmanager
def staging_connection(database_url: str) -> Iterator[Connection]:
    engine = create_engine(database_url, poolclass=NullPool)
    try:
        with engine.connect() as connection:
            connection.execute(text("CREATE TEMP TABLE savepoint_source (id integer)"))
            connection.commit()
            yield connection
    finally:
        engine.dispose()


def ensure_stage(session: Session, stage_kind: str) -> str:
    if stage_kind == "copy_values":
        ensure_reusable_copy_stage(
            session, stage_table="tmp_savepoint_copy", like_table="savepoint_source"
        )
        return "tmp_savepoint_copy"
    _ensure_scratch_tables(session)
    return "tmp_tabular_entity_updates"


def table_oid(connection: Connection, table: str) -> int | None:
    return connection.execute(
        text("SELECT to_regclass(:table)::oid"), {"table": "pg_temp." + table}
    ).scalar_one()


@pytest.mark.parametrize("stage_kind", ["copy_values", "existing_entities"])
def test_creation_rolled_back_inside_savepoint_is_recreated(
    database_url: str, stage_kind: str
) -> None:
    with staging_connection(database_url) as connection, connection.begin() as outer:
        with Session(bind=connection, join_transaction_mode="create_savepoint") as session:
            table = ensure_stage(session, stage_kind)
            assert table_oid(connection, table) is not None
            session.rollback()
            assert table_oid(connection, table) is None
            ensure_stage(session, stage_kind)
            session.execute(text(f"TRUNCATE {table}"))
            assert table_oid(connection, table) is not None
        outer.rollback()


@pytest.mark.parametrize("stage_kind", ["copy_values", "existing_entities"])
@pytest.mark.parametrize("committed", [False, True])
def test_savepoint_rollback_preserves_preexisting_table(
    database_url: str, stage_kind: str, committed: bool
) -> None:
    with staging_connection(database_url) as connection, Session(bind=connection) as session:
        table = ensure_stage(session, stage_kind)
        original_oid = table_oid(connection, table)
        if committed:
            session.commit()
        with session.begin_nested() as nested:
            ensure_stage(session, stage_kind)
            nested.rollback()
        statements = []

        def record(_conn, _cursor, statement, _params, _context, _many):
            statements.append(statement)

        event.listen(connection, "before_cursor_execute", record)
        ensure_stage(session, stage_kind)
        ensure_stage(session, stage_kind)
        event.remove(connection, "before_cursor_execute", record)
        assert table_oid(connection, table) == original_oid
        # Committed stages remain a query-free cache hit after savepoint rollback.
        assert len(statements) == (0 if committed else (1 if stage_kind == "copy_values" else 2))
        session.rollback()
        assert (table_oid(connection, table) is not None) is committed


@pytest.mark.parametrize("stage_kind", ["copy_values", "existing_entities"])
def test_outer_rollback_removes_creation_from_released_savepoint(
    database_url: str, stage_kind: str
) -> None:
    with staging_connection(database_url) as connection:
        outer = connection.begin()
        with Session(bind=connection, join_transaction_mode="create_savepoint") as session:
            table = ensure_stage(session, stage_kind)
            session.commit()
        assert table_oid(connection, table) is not None
        outer.rollback()
        assert table_oid(connection, table) is None
        connection.rollback()
        with Session(bind=connection) as session:
            ensure_stage(session, stage_kind)
            assert table_oid(connection, table) is not None


@pytest.mark.parametrize("stage_kind", ["copy_values", "existing_entities"])
def test_uncertain_creation_survives_commit_then_later_rollback(
    database_url: str, stage_kind: str
) -> None:
    with staging_connection(database_url) as connection, Session(bind=connection) as session:
        table = ensure_stage(session, stage_kind)
        with session.begin_nested() as nested:
            nested.rollback()
        session.commit()
        original_oid = table_oid(connection, table)
        ensure_stage(session, stage_kind)
        session.rollback()
        ensure_stage(session, stage_kind)
        assert table_oid(connection, table) == original_oid


@pytest.mark.parametrize("stage_kind", ["copy_values", "existing_entities"])
@pytest.mark.parametrize("committed", [False, True])
def test_deferred_constraint_commit_failure_rechecks_stage(
    database_url: str, stage_kind: str, committed: bool
) -> None:
    from sqlalchemy.exc import IntegrityError

    with staging_connection(database_url) as connection, Session(bind=connection) as session:
        session.execute(text("CREATE TEMP TABLE commit_parent (id integer PRIMARY KEY)"))
        session.execute(text(
            "CREATE TEMP TABLE commit_child (id integer REFERENCES commit_parent(id) "
            "DEFERRABLE INITIALLY DEFERRED)"
        ))
        session.commit()
        # SQLAlchemy Connection.info may carry unrelated keys of any type.
        connection.info[42] = {"unrelated": "state"}
        table = ensure_stage(session, stage_kind)
        original_oid = table_oid(connection, table)
        if committed:
            session.commit()
        session.execute(text("INSERT INTO commit_child VALUES (1)"))
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()
        ensure_stage(session, stage_kind)
        session.execute(text(f"TRUNCATE {table}"))
        recovered_oid = table_oid(connection, table)
        assert recovered_oid is not None
        assert (recovered_oid == original_oid) is committed
        assert connection.info[42] == {"unrelated": "state"}
