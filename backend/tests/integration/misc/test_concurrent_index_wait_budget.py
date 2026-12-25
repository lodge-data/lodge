"""Concurrent index waits must tolerate readers without widening ALTER locks."""

import time
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError

from backend.core.db.migration_timeouts import install_migration_timeouts
from backend.migrations.concurrent_indexes import ensure_index_concurrently


@pytest.fixture
def guarded_engine(engine: Engine) -> Iterator[Engine]:
    guarded = create_engine(engine.url)
    install_migration_timeouts(guarded)
    try:
        yield guarded
    finally:
        guarded.dispose()


def test_concurrent_index_retries_with_bounded_wait_for_existing_writer(
    guarded_engine: Engine,
) -> None:
    engine = guarded_engine
    schema = f"index_wait_{uuid.uuid4().hex}"
    with engine.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        connection.execute(text(f'CREATE TABLE "{schema}".items (id integer)'))
        connection.execute(text(f'INSERT INTO "{schema}".items VALUES (1)'))

    def build(wait_ms: int) -> bool:
        with engine.connect() as connection:
            connection.execute(text(f'SET search_path TO "{schema}"'))
            connection.commit()
            context = MigrationContext.configure(connection)
            try:
                with context.begin_transaction():
                    ensure_index_concurrently(
                        Operations(context),
                        index_name="items_idx",
                        table_name="items",
                        columns=["id"],
                        expected_fragments=("(id)",),
                        lock_timeout_ms=wait_ms,
                    )
                return bool(
                    connection.execute(
                        text(
                            "SELECT indisvalid FROM pg_index WHERE indexrelid='items_idx'::regclass"
                        )
                    ).scalar_one()
                )
            finally:
                connection.rollback()
                connection.execute(text("RESET search_path"))
                connection.commit()

    try:
        with engine.connect() as blocker:
            blocker.execute(text(f'UPDATE "{schema}".items SET id=2'))
            with pytest.raises(OperationalError, match="lock timeout"):
                build(50)
            with ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(build, 2000)
                try:
                    time.sleep(0.15)
                    assert not future.done()
                finally:
                    blocker.rollback()
                assert future.result(timeout=5)
    finally:
        with engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))


def test_cleanup_migration_only_widens_concurrent_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    import importlib

    migration = importlib.import_module(
        "backend.migrations.versions.0536_mapping_driven_assertion_cleanup"
    )
    calls = []
    monkeypatch.setattr(
        migration, "replace_index_concurrently", lambda *args, **kw: calls.append(kw)
    )
    migration.upgrade()
    migration.downgrade()
    assert len(calls) == 4
    assert all(call["lock_timeout_ms"] == 300000 for call in calls)


def test_concurrent_drop_retries_short_waits_until_the_writer_finishes(
    guarded_engine: Engine,
) -> None:
    from backend.migrations.concurrent_indexes import drop_index_concurrently

    engine = guarded_engine
    schema = f"index_drop_{uuid.uuid4().hex}"
    with engine.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        connection.execute(text(f'CREATE TABLE "{schema}".items (id integer)'))
        connection.execute(text(f'CREATE INDEX items_idx ON "{schema}".items (id)'))
        connection.execute(text(f'INSERT INTO "{schema}".items VALUES (1)'))

    def drop(attempts: int) -> bool:
        with engine.connect() as connection:
            connection.execute(text(f'SET search_path TO "{schema}"'))
            connection.commit()
            context = MigrationContext.configure(connection)
            try:
                with context.begin_transaction():
                    drop_index_concurrently(
                        Operations(context),
                        "items_idx",
                        lock_timeout_ms=50,
                        attempts=attempts,
                        pause_seconds=0.05,
                    )
                return (
                    connection.execute(text("SELECT to_regclass('items_idx')")).scalar_one() is None
                )
            finally:
                connection.rollback()
                connection.execute(text("RESET search_path"))
                connection.commit()

    try:
        with engine.connect() as blocker:
            blocker.execute(text(f'UPDATE "{schema}".items SET id=2'))
            with pytest.raises(OperationalError, match="lock timeout"):
                drop(1)
            with ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(drop, 200)
                try:
                    time.sleep(0.3)
                    assert not future.done()
                finally:
                    blocker.rollback()
                assert future.result(timeout=10)
    finally:
        with engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))


def test_entity_type_cover_builds_with_the_long_wait_and_retries_the_drop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import importlib

    from backend.migrations.concurrent_indexes import LONG_BUILD_LOCK_TIMEOUT_MS

    migration = importlib.import_module("backend.migrations.versions.0610_entity_type_branch_cover")
    calls: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        migration, "ensure_index_concurrently", lambda *_a, **kw: calls.append(("build", kw))
    )
    monkeypatch.setattr(
        migration,
        "drop_index_concurrently",
        lambda _op, name, **kw: calls.append(("drop", {"index_name": name, **kw})),
    )
    migration.upgrade()
    # The replacement exists before the old index goes.
    assert [(step, kw["index_name"]) for step, kw in calls] == [
        ("build", "ix_entities_active_branch_type"),
        ("drop", "ix_entities_project_tenant_active_type"),
    ]
    assert calls[0][1]["build_lock_timeout_ms"] == LONG_BUILD_LOCK_TIMEOUT_MS
    assert calls[1][1]["attempts"] > 1


def test_replacement_build_statement_deadline_preserves_the_old_index(guarded_engine):
    from backend.migrations.concurrent_indexes import replace_index_concurrently

    schema = f"index_deadline_{uuid.uuid4().hex}"
    with guarded_engine.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        connection.execute(text(f'CREATE TABLE "{schema}".items (id integer, value integer)'))
        connection.execute(text(f'INSERT INTO "{schema}".items VALUES (1, 1)'))
        connection.execute(text(f'CREATE INDEX items_idx ON "{schema}".items (id)'))
    try:
        with guarded_engine.connect() as blocker, guarded_engine.connect() as connection:
            blocker.execute(text(f'UPDATE "{schema}".items SET value=2'))
            connection.execute(text(f'SET search_path TO "{schema}"'))
            connection.commit()
            context = MigrationContext.configure(connection)
            with pytest.raises(OperationalError, match="statement timeout"):
                with context.begin_transaction():
                    replace_index_concurrently(
                        Operations(context),
                        index_name="items_idx",
                        replacement_name="items_idx_replacement",
                        table_name="items",
                        columns=["id", "value"],
                        expected_fragments=("(id, value)",),
                        build_lock_timeout_ms=2_000,
                        build_statement_timeout_ms=50,
                    )
            blocker.rollback()
            connection.rollback()
            assert connection.execute(
                text("SELECT indisvalid FROM pg_index WHERE indexrelid='items_idx'::regclass")
            ).scalar_one()
    finally:
        with guarded_engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))


@pytest.mark.parametrize("timeout", [0, -1])
def test_concurrent_build_refuses_an_unbounded_statement_deadline(timeout):
    with pytest.raises(ValueError, match="positive statement timeout"):
        ensure_index_concurrently(
            None,
            index_name="items_idx",
            table_name="items",
            columns=["id"],
            expected_fragments=("(id)",),
            build_statement_timeout_ms=timeout,
        )


def test_property_range_cover_migration_extends_only_the_online_build(monkeypatch):
    import importlib

    from backend.migrations.concurrent_indexes import LONG_BUILD_STATEMENT_TIMEOUT_MS

    migration = importlib.import_module(
        "backend.migrations.versions.0751_property_value_range_covers"
    )
    calls = []
    monkeypatch.setattr(migration, "replace_index_concurrently", lambda *a, **kw: calls.append(kw))
    migration.upgrade()
    migration.downgrade()
    assert len(calls) == 4
    assert all(
        call["build_statement_timeout_ms"] == LONG_BUILD_STATEMENT_TIMEOUT_MS for call in calls
    )
    assert all("lock_timeout_ms" not in call for call in calls)


def test_inference_receipt_index_waits_for_old_snapshots_without_widening_drops(monkeypatch):
    import importlib

    from backend.migrations.concurrent_indexes import LONG_BUILD_LOCK_TIMEOUT_MS

    migration = importlib.import_module(
        "backend.migrations.versions.0754a_entity_embedding_inference_custody"
    )
    calls = []
    monkeypatch.setattr(migration, "execute_with_lock_retries", lambda *_a, **_kw: None)
    monkeypatch.setattr(migration, "_serving_input_floors", lambda **_kw: None)
    monkeypatch.setattr(migration, "prepare_ontology_studio", lambda *_a: None)
    monkeypatch.setattr(migration, "ensure_index_concurrently", lambda *_a, **kw: calls.append(kw))
    migration.upgrade()
    assert len(calls) == 1
    assert calls[0]["index_name"] == "ix_entity_embeddings_inference_request"
    assert calls[0]["build_lock_timeout_ms"] == LONG_BUILD_LOCK_TIMEOUT_MS
    assert "lock_timeout_ms" not in calls[0]
