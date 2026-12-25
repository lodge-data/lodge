"""DDL on a busy table outlasts a writer by retrying short attempts.

Production materializations hold row-exclusive locks on the graph tables for a
minute or more, so a trigger install that tries once under the 250 ms migration
lock timeout fails every deploy. ``execute_with_lock_retries`` retries each step
in its own transaction until the writer lets go, and never holds a lock while it
waits for the next one.
"""

from __future__ import annotations

import threading
import time

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import NullPool

from backend.core.db.migration_timeouts import install_migration_timeouts
from backend.migrations.lock_retry import (
    execute_with_lock_retries,
    replace_in_place,
    trigger_steps,
)

pytestmark = pytest.mark.integration

_TABLE = "migration_lock_retry_probe"
_HOLD_SECONDS = 1.5
_FUNCTION = (
    "CREATE OR REPLACE FUNCTION migration_lock_retry_probe_fn() RETURNS trigger "
    "LANGUAGE plpgsql AS $$ BEGIN RETURN NEW; END $$"
)
_DROP = f"DROP TRIGGER IF EXISTS trg_lock_retry_probe ON {_TABLE}"
_CREATE = (
    f"CREATE TRIGGER trg_lock_retry_probe BEFORE INSERT ON {_TABLE} "
    "FOR EACH ROW EXECUTE FUNCTION migration_lock_retry_probe_fn()"
)


def test_trigger_steps_keep_each_drop_with_its_create() -> None:
    steps = trigger_steps([_FUNCTION, _DROP, _CREATE, "SELECT 1"])

    assert steps == [_FUNCTION, f"{_DROP};\n{_CREATE}", "SELECT 1"]
    # A drop with no matching create stays on its own.
    assert trigger_steps([_DROP, "SELECT 1"]) == [_DROP, "SELECT 1"]


def test_drop_then_create_becomes_an_atomic_replacement() -> None:
    assert replace_in_place(f"{_DROP};\n{_CREATE}") == _CREATE.replace(
        "CREATE TRIGGER", "CREATE OR REPLACE TRIGGER", 1
    )
    qualified = _DROP.replace(f" ON {_TABLE}", f" ON public.{_TABLE}")
    assert replace_in_place(f"{qualified}; {_CREATE}").startswith(
        "CREATE OR REPLACE TRIGGER trg_lock_retry_probe "
    )
    # A drop of a different trigger, a lone drop, or a constraint trigger keep their form.
    other = _CREATE.replace("trg_lock_retry_probe", "trg_other")
    assert replace_in_place(f"{_DROP};\n{other}") == f"{_DROP};\n{other}"
    assert replace_in_place(_DROP) == _DROP
    constraint = _CREATE.replace("CREATE TRIGGER", "CREATE CONSTRAINT TRIGGER")
    assert replace_in_place(f"{_DROP};\n{constraint}") == f"{_DROP};\n{constraint}"


def _run(engine, steps, *, attempts: int) -> float:
    with engine.connect() as connection:
        context = MigrationContext.configure(connection)
        with context.begin_transaction():
            started = time.monotonic()
            execute_with_lock_retries(
                Operations(context), steps, attempts=attempts, pause_seconds=0.05
            )
            return time.monotonic() - started


def test_trigger_install_retries_until_a_writer_releases(database_url: str) -> None:
    plain = create_engine(database_url, poolclass=NullPool)
    guarded = create_engine(database_url, poolclass=NullPool)
    install_migration_timeouts(guarded, lock_timeout_ms=100, statement_timeout_ms=5_000)
    try:
        with plain.begin() as setup:
            setup.execute(text(f"DROP TABLE IF EXISTS {_TABLE}"))
            setup.execute(text(f"CREATE TABLE {_TABLE} (id int primary key)"))
        steps = trigger_steps([_FUNCTION, _DROP, _CREATE])

        writer = plain.connect()
        writer.begin()
        writer.execute(text(f"INSERT INTO {_TABLE} VALUES (1)"))  # holds ROW EXCLUSIVE
        releaser = threading.Timer(_HOLD_SECONDS, writer.close)
        releaser.start()
        try:
            # Too few attempts to outlast the writer: the step gives up cleanly.
            with pytest.raises(OperationalError, match="lock timeout"):
                _run(guarded, steps, attempts=2)
            waited = _run(guarded, steps, attempts=200)
        finally:
            releaser.join()
            writer.close()

        assert waited > 0.5, "the install cannot have succeeded while the writer held its lock"
        with plain.connect() as check:
            installed = check.execute(
                text("SELECT count(*) FROM pg_trigger WHERE tgname = 'trg_lock_retry_probe'")
            ).scalar_one()
        assert installed == 1
    finally:
        with plain.begin() as teardown:
            teardown.execute(text(f"DROP TABLE IF EXISTS {_TABLE}"))
            teardown.execute(text("DROP FUNCTION IF EXISTS migration_lock_retry_probe_fn()"))
        plain.dispose()
        guarded.dispose()


def test_trigger_replacement_does_not_wait_for_readers(database_url: str) -> None:
    """Row security reads some tables on every query, so a reader always holds a lock."""

    plain = create_engine(database_url, poolclass=NullPool)
    guarded = create_engine(database_url, poolclass=NullPool)
    install_migration_timeouts(guarded, lock_timeout_ms=100, statement_timeout_ms=5_000)
    try:
        with plain.begin() as setup:
            setup.execute(text(f"DROP TABLE IF EXISTS {_TABLE}"))
            setup.execute(text(f"CREATE TABLE {_TABLE} (id int primary key)"))
            setup.execute(text(_FUNCTION))
            setup.execute(text(_CREATE))
        reader = plain.connect()
        reader.begin()
        reader.execute(text(f"SELECT count(*) FROM {_TABLE}"))  # holds ACCESS SHARE
        try:
            # One attempt suffices: the replacement never queues behind the reader.
            _run(guarded, trigger_steps([_DROP, _CREATE]), attempts=1)
        finally:
            reader.close()
        with plain.connect() as check:
            installed = check.execute(
                text("SELECT count(*) FROM pg_trigger WHERE tgname = 'trg_lock_retry_probe'")
            ).scalar_one()
        assert installed == 1
    finally:
        with plain.begin() as teardown:
            teardown.execute(text(f"DROP TABLE IF EXISTS {_TABLE}"))
            teardown.execute(text("DROP FUNCTION IF EXISTS migration_lock_retry_probe_fn()"))
        plain.dispose()
        guarded.dispose()


def _probe_table(engine) -> None:
    with engine.begin() as setup:
        setup.execute(text(f"DROP TABLE IF EXISTS {_TABLE}"))
        setup.execute(text(f"CREATE TABLE {_TABLE} (id int primary key)"))


def test_exclusive_ddl_clears_a_slow_reader(database_url: str, monkeypatch) -> None:
    """A long read holds ACCESS SHARE throughout; the step cancels it, never waiting forever."""

    from backend.migrations import lock_retry

    monkeypatch.setattr(lock_retry, "SLOW_READER_SECONDS", 0.3)
    monkeypatch.setattr(lock_retry, "CANCEL_AFTER_ATTEMPTS", 2)
    plain = create_engine(database_url, poolclass=NullPool)
    guarded = create_engine(database_url, poolclass=NullPool)
    install_migration_timeouts(guarded, lock_timeout_ms=100, statement_timeout_ms=5_000)
    try:
        _probe_table(plain)
        reader = plain.connect()
        reader.begin()
        reader.execute(text(f"SELECT count(*) FROM {_TABLE}"))  # ACCESS SHARE, then idle
        time.sleep(0.5)
        try:
            _run(guarded, [f"ALTER TABLE {_TABLE} ADD COLUMN IF NOT EXISTS note text"], attempts=40)
            with pytest.raises(OperationalError):
                reader.execute(text("SELECT 1"))  # its session was ended
        finally:
            reader.close()
        with plain.connect() as check:
            added = check.execute(
                text(
                    "SELECT count(*) FROM information_schema.columns "
                    f"WHERE table_name = '{_TABLE}' AND column_name = 'note'"
                )
            ).scalar_one()
        assert added == 1
    finally:
        with plain.begin() as teardown:
            teardown.execute(text(f"DROP TABLE IF EXISTS {_TABLE}"))
        plain.dispose()
        guarded.dispose()


def test_exclusive_ddl_never_cancels_a_writer(database_url: str, monkeypatch) -> None:
    from backend.migrations import lock_retry

    monkeypatch.setattr(lock_retry, "SLOW_READER_SECONDS", 0.3)
    monkeypatch.setattr(lock_retry, "CANCEL_AFTER_ATTEMPTS", 2)
    plain = create_engine(database_url, poolclass=NullPool)
    guarded = create_engine(database_url, poolclass=NullPool)
    install_migration_timeouts(guarded, lock_timeout_ms=100, statement_timeout_ms=5_000)
    try:
        _probe_table(plain)
        writer = plain.connect()
        writer.begin()
        writer.execute(text(f"INSERT INTO {_TABLE} VALUES (1)"))  # ROW EXCLUSIVE
        time.sleep(0.5)
        try:
            with pytest.raises(OperationalError, match="lock timeout"):
                _run(
                    guarded,
                    [f"ALTER TABLE {_TABLE} ADD COLUMN IF NOT EXISTS note text"],
                    attempts=6,
                )
            # The writer's transaction is intact and can still commit.
            writer.execute(text(f"INSERT INTO {_TABLE} VALUES (2)"))
            writer.commit()
        finally:
            writer.close()
        with plain.connect() as check:
            rows = check.execute(text(f"SELECT count(*) FROM {_TABLE}")).scalar_one()
        assert rows == 2
    finally:
        with plain.begin() as teardown:
            teardown.execute(text(f"DROP TABLE IF EXISTS {_TABLE}"))
        plain.dispose()
        guarded.dispose()


def test_lock_retries_run_inside_an_existing_autocommit_block(database_url: str) -> None:
    """A batched backfill calls the helper from inside its own autocommit block."""

    plain = create_engine(database_url, poolclass=NullPool)
    try:
        _probe_table(plain)
        with plain.connect() as connection:
            context = MigrationContext.configure(connection)
            with context.begin_transaction():
                operations = Operations(context)
                with context.autocommit_block():
                    execute_with_lock_retries(
                        operations, [f"ALTER TABLE {_TABLE} ADD COLUMN IF NOT EXISTS nested text"]
                    )
        with plain.connect() as check:
            added = check.execute(
                text(
                    "SELECT count(*) FROM information_schema.columns "
                    f"WHERE table_name = '{_TABLE}' AND column_name = 'nested'"
                )
            ).scalar_one()
        assert added == 1
    finally:
        with plain.begin() as teardown:
            teardown.execute(text(f"DROP TABLE IF EXISTS {_TABLE}"))
        plain.dispose()
