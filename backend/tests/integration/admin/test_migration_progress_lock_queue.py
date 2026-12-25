"""Queued migration locks must yield before independent worker progress expires."""

import threading
import time
import uuid

from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import NullPool

from backend.core.db.migration_timeouts import install_migration_timeouts
from backend.core.runtime.sessions import HEARTBEAT_LOCK_TIMEOUT_MS


def test_queued_migration_does_not_abort_progress(database_url):
    table = f"migration_progress_{uuid.uuid4().hex}"
    plain = create_engine(database_url, poolclass=NullPool)
    migration = create_engine(database_url, poolclass=NullPool)
    install_migration_timeouts(migration)
    outcomes = []
    started = threading.Event()
    pid = []

    def alter():
        try:
            with migration.begin() as connection:
                pid.append(connection.scalar(text("SELECT pg_backend_pid()")))
                started.set()
                connection.execute(text(f"ALTER TABLE {table} ADD COLUMN extra integer"))
        except OperationalError as exc:
            outcomes.append(getattr(exc.orig, "pgcode", None))

    thread = threading.Thread(target=alter)
    try:
        with plain.begin() as setup:
            setup.execute(text(f"CREATE TABLE {table} (id integer PRIMARY KEY, progress integer)"))
            setup.execute(text(f"INSERT INTO {table} VALUES (1, 0)"))
        with plain.connect() as work:
            # The atomic work transaction holds only AccessShare. Progress in
            # another session is compatible until the migration queues ahead.
            work.execute(text(f"SELECT * FROM {table}"))
            thread.start()
            assert started.wait(5)
            with plain.connect() as observer:
                deadline = time.monotonic() + 2
                while not observer.scalar(
                    text(
                        "SELECT EXISTS (SELECT 1 FROM pg_locks "
                        "WHERE pid=:pid AND mode='AccessExclusiveLock' AND NOT granted)"
                    ),
                    {"pid": pid[0]},
                ):
                    assert time.monotonic() < deadline, "DDL never queued"
                    time.sleep(0.005)
            with plain.begin() as progress:
                # Leave scheduler/transport margin below the worker's deadline;
                # identical DDL and heartbeat ceilings provide no such margin.
                budget = HEARTBEAT_LOCK_TIMEOUT_MS - 500
                progress.execute(text(f"SET LOCAL lock_timeout='{budget}ms'"))
                progress.execute(text(f"UPDATE {table} SET progress=1 WHERE id=1"))
            thread.join(6)
            assert not thread.is_alive()
            assert outcomes == ["55P03"]
            assert work.scalar(text(f"SELECT progress FROM {table} WHERE id=1")) == 1
        # The same migration succeeds after normal work drain; no lost DDL.
        with migration.begin() as connection:
            connection.execute(text(f"ALTER TABLE {table} ADD COLUMN extra integer"))
    finally:
        if thread.ident is not None:
            thread.join(6)
        with plain.begin() as cleanup:
            cleanup.execute(text(f"DROP TABLE IF EXISTS {table}"))
        plain.dispose()
        migration.dispose()
