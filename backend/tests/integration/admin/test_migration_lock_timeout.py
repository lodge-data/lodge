"""The Alembic connection must never wait forever on a lock.

Regression coverage for the night migration 0404 ran an unbounded
``ALTER TABLE conversations DROP CONSTRAINT ...``, queued behind an open transaction,
and parked every subsequent reader behind its pending ACCESS EXCLUSIVE request until the
API stopped answering.
"""

from __future__ import annotations

import importlib
import logging
import threading
import time
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import NullPool

from backend.core.db.migration_timeouts import (
    MIGRATION_LOCK_TIMEOUT_MS,
    MIGRATION_STATEMENT_TIMEOUT_MS,
    bounded_concurrent_migration_ddl,
    install_migration_timeouts,
    statement_is_timeout_exempt,
)

pytestmark = pytest.mark.integration

_ENV_PY = Path(__file__).resolve().parents[3] / "migrations" / "env.py"

# Short enough to keep the test to a couple of seconds, far enough apart that the
# assertions cannot flip on a slow machine: the blocker is held for eight lock timeouts.
_PROBE_LOCK_TIMEOUT_MS = 250
_PROBE_STATEMENT_TIMEOUT_MS = 500
_BLOCKER_HOLD_SECONDS = 2.0
_PROBE_TABLE = "migration_timeout_probe"
_BOUNDED_INDEX_PROBE_TABLE = "migration_bounded_index_probe"


def _observed_timeouts(connection) -> dict[str, str]:
    return dict(
        connection.execute(
            text(
                "select name, setting from pg_settings "
                "where name in ('lock_timeout', 'statement_timeout')"
            )
        ).all()
    )


def test_alembic_env_installs_the_timeout_guard() -> None:
    source = _ENV_PY.read_text(encoding="utf-8")

    assert "from backend.core.db.migration_timeouts import install_migration_timeouts" in source, (
        "the migration environment must import the timeout guard"
    )
    assert "install_migration_timeouts(connectable)" in source, (
        "the migration environment must bound lock waits; without it one blocked DDL "
        "statement takes the API down"
    )
    # On the engine, before the first connection is opened: a guard installed after the
    # first statement is a guard the first statement escaped.
    assert source.index("install_migration_timeouts(connectable)") < source.index(
        "with connectable.connect()"
    )


def test_relationship_policy_migration_keeps_the_shared_lock_budget(
    database_url: str, owner_engine
) -> None:
    """The actual migration must yield before worker heartbeat deadlines."""
    migration = importlib.import_module(
        "backend.migrations.versions.0665_relationship_policy_probe_indexes"
    )
    guarded_engine = create_engine(database_url, poolclass=NullPool)
    install_migration_timeouts(guarded_engine)
    try:
        with owner_engine.connect() as blocker:
            blocker.begin()
            blocker.execute(text("LOCK TABLE entity_relationships IN ACCESS SHARE MODE"))
            with guarded_engine.connect() as connection:
                context = MigrationContext.configure(connection)
                started = time.monotonic()
                with pytest.raises(OperationalError) as blocked:
                    with context.begin_transaction(), Operations.context(context):
                        migration.upgrade()
                waited = time.monotonic() - started
                assert "lock timeout" in str(blocked.value)
                assert waited < 2.0, (
                    f"migration waited {waited:.2f}s instead of retaining the shared "
                    f"{MIGRATION_LOCK_TIMEOUT_MS}ms lock budget"
                )
    finally:
        guarded_engine.dispose()


def test_concurrent_ddl_is_the_only_exemption() -> None:
    # The statements this repo's migrations actually emit.
    assert statement_is_timeout_exempt(
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_foo ON foo (bar)"
    )
    assert statement_is_timeout_exempt("DROP INDEX CONCURRENTLY IF EXISTS ix_foo")
    assert statement_is_timeout_exempt("\n            CREATE INDEX CONCURRENTLY ix_foo ON foo (b)")
    assert statement_is_timeout_exempt("CREATE UNIQUE INDEX CONCURRENTLY ix_foo ON foo (bar)")
    assert statement_is_timeout_exempt("REFRESH MATERIALIZED VIEW CONCURRENTLY mv_foo")

    # The rest of the CONCURRENTLY family. These are not emitted yet, but a
    # closed list of three statement heads meant the first index-maintenance
    # migration would have had a 15-minute ceiling silently applied to it and
    # been killed mid-rebuild.
    assert statement_is_timeout_exempt("REINDEX INDEX CONCURRENTLY ix_foo")
    assert statement_is_timeout_exempt("REINDEX TABLE CONCURRENTLY foo")
    assert statement_is_timeout_exempt("REINDEX (VERBOSE) TABLE CONCURRENTLY foo")
    # The one form where CONCURRENTLY is the last token rather than an early one.
    assert statement_is_timeout_exempt("ALTER TABLE parts DETACH PARTITION parts_2026 CONCURRENTLY")
    assert statement_is_timeout_exempt(
        "ALTER TABLE parts DETACH PARTITION parts_2026 CONCURRENTLY;"
    )

    assert not statement_is_timeout_exempt("CREATE INDEX ix_foo ON foo (bar)")
    assert not statement_is_timeout_exempt(
        'ALTER TABLE conversations DROP CONSTRAINT "conversations_test_run_id_fkey"'
    )
    # The word alone must not buy an exemption for DDL that takes ACCESS EXCLUSIVE.
    assert not statement_is_timeout_exempt(
        "ALTER TABLE conversations ADD COLUMN x int -- built CONCURRENTLY in 0034"
    )
    # DETACH PARTITION is anchored at both ends, so trailing DDL cannot ride in
    # behind the keyword.
    assert not statement_is_timeout_exempt(
        "ALTER TABLE parts DETACH PARTITION p CONCURRENTLY, DROP CONSTRAINT c"
    )


def test_an_uncovered_concurrent_ddl_form_is_bounded_but_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Failing closed is right; failing closed and silently is not.

    An unrecognised statement should keep its ceiling. But a CONCURRENTLY form
    this matcher does not know is a gap in the matcher, and the symptom -- a
    long index build killed at 15 minutes -- gives no hint that the ceiling was
    the cause. So the gap is logged where the ceiling is applied.
    """

    with caplog.at_level(logging.WARNING, logger="backend.core.db.migration_timeouts"):
        assert not statement_is_timeout_exempt("CREATE WIDGET CONCURRENTLY w")
    assert any("no known exempt form" in record.message for record in caplog.records)

    # DML carrying the word in a literal is not a missed exemption, and must
    # not warn -- a warning that cries wolf is one nobody reads.
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="backend.core.db.migration_timeouts"):
        assert not statement_is_timeout_exempt(
            "INSERT INTO notes (body) VALUES ('rebuild CONCURRENTLY tonight')"
        )
    assert not caplog.records


def test_migration_connection_carries_the_ceiling(database_url: str) -> None:
    engine = create_engine(database_url, poolclass=NullPool)
    install_migration_timeouts(engine)
    try:
        with engine.connect() as conn:
            observed = dict(
                conn.execute(
                    text(
                        "select name, setting from pg_settings "
                        "where name in ('lock_timeout', 'statement_timeout')"
                    )
                ).all()
            )
    finally:
        engine.dispose()

    # pg_settings reports both of these in milliseconds.
    assert observed["lock_timeout"] == str(MIGRATION_LOCK_TIMEOUT_MS)
    assert observed["statement_timeout"] == str(MIGRATION_STATEMENT_TIMEOUT_MS)


def test_bounded_concurrent_ddl_uses_override_then_restores_listener_mode(
    database_url: str,
) -> None:
    """The helper and timeout listener share one source of session truth.

    Direct SET/RESET calls used to be overwritten by the listener before the
    concurrent statement, then leave its cache saying "bounded" while
    PostgreSQL had actually been RESET to zero. This observes both sides of
    the override on the real guarded engine.
    """

    default_lock_ms = 211
    default_statement_ms = 433
    online_lock_ms = 677
    online_statement_ms = 1_099
    plain_engine = create_engine(database_url, poolclass=NullPool)
    guarded_engine = create_engine(database_url, poolclass=NullPool)
    install_migration_timeouts(
        guarded_engine,
        lock_timeout_ms=default_lock_ms,
        statement_timeout_ms=default_statement_ms,
    )
    try:
        with plain_engine.begin() as setup:
            setup.execute(text(f"DROP TABLE IF EXISTS {_BOUNDED_INDEX_PROBE_TABLE}"))
            setup.execute(text(f"CREATE TABLE {_BOUNDED_INDEX_PROBE_TABLE} (value integer)"))

        with guarded_engine.connect() as connection:
            context = MigrationContext.configure(connection)
            with context.begin_transaction():
                with context.autocommit_block():
                    with bounded_concurrent_migration_ddl(
                        connection,
                        lock_timeout_ms=online_lock_ms,
                        statement_timeout_ms=online_statement_ms,
                    ):
                        inside = _observed_timeouts(connection)
                        connection.execute(
                            text(
                                "CREATE INDEX CONCURRENTLY "
                                f"ix_{_BOUNDED_INDEX_PROBE_TABLE}_value "
                                f"ON {_BOUNDED_INDEX_PROBE_TABLE} (value)"
                            )
                        )
                        after_create = _observed_timeouts(connection)

                restored = _observed_timeouts(connection)

        assert inside == {
            "lock_timeout": str(online_lock_ms),
            "statement_timeout": str(online_statement_ms),
        }
        assert after_create == inside
        assert restored == {
            "lock_timeout": str(default_lock_ms),
            "statement_timeout": str(default_statement_ms),
        }
    finally:
        with plain_engine.begin() as teardown:
            teardown.execute(text(f"DROP TABLE IF EXISTS {_BOUNDED_INDEX_PROBE_TABLE}"))
        plain_engine.dispose()
        guarded_engine.dispose()


def test_blocked_ddl_dies_but_concurrent_index_waits(database_url: str) -> None:
    """The whole point, end to end, against a real blocked lock.

    A plain ALTER behind a conflicting lock must be cancelled instead of queueing the
    rest of the database behind it. A CREATE INDEX CONCURRENTLY behind the same lock must
    be allowed to wait it out.
    """

    plain_engine = create_engine(database_url, poolclass=NullPool)
    guarded_engine = create_engine(database_url, poolclass=NullPool)
    install_migration_timeouts(
        guarded_engine,
        lock_timeout_ms=_PROBE_LOCK_TIMEOUT_MS,
        statement_timeout_ms=_PROBE_STATEMENT_TIMEOUT_MS,
    )

    try:
        with plain_engine.begin() as setup:
            setup.execute(text(f"DROP TABLE IF EXISTS {_PROBE_TABLE}"))
            setup.execute(text(f"CREATE TABLE {_PROBE_TABLE} (id int primary key, note text)"))

        blocker = plain_engine.connect()
        released = threading.Event()

        def _hold_then_release() -> None:
            time.sleep(_BLOCKER_HOLD_SECONDS)
            released.set()
            blocker.close()

        releaser = threading.Thread(target=_hold_then_release, daemon=True)
        try:
            blocker.begin()
            blocker.execute(text(f"LOCK TABLE {_PROBE_TABLE} IN ACCESS EXCLUSIVE MODE"))
            releaser.start()

            with guarded_engine.connect() as guarded:
                started = time.monotonic()
                with pytest.raises(OperationalError) as blocked:
                    guarded.execute(text(f"ALTER TABLE {_PROBE_TABLE} ADD COLUMN extra int"))
                waited = time.monotonic() - started

            assert "lock timeout" in str(blocked.value)
            assert not released.is_set(), (
                "the ALTER outlived the blocker, so nothing was proven about the ceiling"
            )
            assert waited < _BLOCKER_HOLD_SECONDS

            # Through a real Alembic autocommit_block, the shape every CONCURRENTLY
            # migration in versions/ uses: bounded DDL first, then the index build on the
            # same session. The exemption has to survive that switch.
            with guarded_engine.connect() as concurrent:
                ctx = MigrationContext.configure(concurrent)
                with ctx.begin_transaction():
                    concurrent.execute(text("SELECT 1"))
                    with ctx.autocommit_block():
                        concurrent.execute(
                            text(
                                f"CREATE INDEX CONCURRENTLY ix_{_PROBE_TABLE}_note "
                                f"ON {_PROBE_TABLE} (note)"
                            )
                        )

            # It could only have succeeded by outwaiting the blocker, which held the table
            # for eight times the ceiling the ALTER above died on.
            assert released.is_set()
        finally:
            # ident stays None if the lock could not be taken and the thread never ran.
            if releaser.ident is not None:
                releaser.join(timeout=_BLOCKER_HOLD_SECONDS * 3)
            blocker.close()
    finally:
        with plain_engine.begin() as teardown:
            teardown.execute(text(f"DROP TABLE IF EXISTS {_PROBE_TABLE}"))
        plain_engine.dispose()
        guarded_engine.dispose()
