"""Analytics preparation resumes safely without holding locks across live tables."""

import importlib
import threading
import time
import uuid

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from backend.core.db.migration_timeouts import install_migration_timeouts
from backend.migrations import lock_retry

pytestmark = pytest.mark.integration
revision = importlib.import_module("backend.migrations.versions.0740_viewer_analysis_authority")


def install(engine, monkeypatch):
    with engine.connect() as connection:
        context = MigrationContext.configure(connection)
        with context.begin_transaction():
            monkeypatch.setattr(revision, "op", Operations(context))
            revision.upgrade()
            # Reentering a historical installer must leave the current journal
            # contract intact for subsequent runtime reads and source writes.
            current = importlib.import_module(
                "backend.migrations.versions.0754_network_admission_transaction_clock"
            )
            monkeypatch.setattr(current, "op", Operations(context))
            current.upgrade()


def test_analytics_install_retries_a_live_writer_and_keeps_reads_available(
    database_url, monkeypatch
):
    plain = create_engine(database_url, poolclass=NullPool)
    guarded = create_engine(database_url, poolclass=NullPool)
    install_migration_timeouts(guarded, lock_timeout_ms=100, statement_timeout_ms=5000)
    timed_out = threading.Event()
    original = lock_retry._lock_not_available

    def observed(error):
        retry = original(error)
        if retry:
            timed_out.set()
        return retry

    monkeypatch.setattr(lock_retry, "_lock_not_available", observed)
    errors = []

    def run():
        try:
            install(guarded, monkeypatch)
        except Exception as error:
            errors.append(error)

    writer = plain.connect()
    writer.begin()
    writer.execute(text("LOCK TABLE public.entities IN ROW EXCLUSIVE MODE"))
    thread = threading.Thread(target=run)
    thread.start()
    try:
        assert timed_out.wait(10), "actual entities writer must force a bounded DDL retry"
        with plain.begin() as reader:
            reader.execute(text("SET LOCAL statement_timeout='500ms'"))
            started = time.monotonic()
            reader.execute(text("SELECT count(*) FROM public.entities"))
            reader.execute(text("SELECT count(*) FROM public.projects"))
            assert time.monotonic() - started < 0.5
            assert (
                reader.scalar(
                    text("""
                SELECT count(*) FROM pg_locks WHERE pid<>pg_backend_pid()
                  AND relation='public.projects'::regclass AND granted
                  AND mode IN ('ShareRowExclusiveLock','AccessExclusiveLock')
            """)
                )
                == 0
            ), "an earlier live-table lock must not survive the later blocked step"
    finally:
        writer.close()
        thread.join(30)
        plain.dispose()
        guarded.dispose()
    assert not thread.is_alive()
    assert not errors


def test_analytics_partial_trigger_install_reenters_without_losing_private_state(
    database_url, monkeypatch
):
    engine = create_engine(database_url, poolclass=NullPool)
    project_id = uuid.uuid4()
    try:
        with engine.begin() as setup:
            setup.execute(
                text("INSERT INTO lodge_private.network_analysis_changes(project_id) VALUES(:p)"),
                {"p": project_id},
            )
            setup.execute(
                text("""
                DROP TRIGGER lodge_network_analysis_insert ON public.entities;
                DROP TRIGGER lodge_network_analysis_delete ON public.public_app_access_policies;
            """)
            )
        install(engine, monkeypatch)
        install(engine, monkeypatch)
        with engine.connect() as check:
            assert (
                check.scalar(
                    text("""
                SELECT count(*) FROM pg_trigger
                WHERE tgname LIKE 'lodge_network_analysis_%' AND NOT tgisinternal
            """)
                )
                == len(revision._INPUTS) * 4
            )
            assert (
                check.scalar(
                    text(
                        "SELECT count(*) FROM lodge_private.network_analysis_changes "
                        "WHERE project_id=:p"
                    ),
                    {"p": project_id},
                )
                == 1
            )
            assert (
                check.scalar(
                    text("""
                SELECT count(*) FROM pg_constraint
                WHERE conrelid='lodge_private.network_analysis_receipts'::regclass
                  AND contype='f' AND convalidated
            """)
                )
                == 3
            )
    finally:
        with engine.begin() as cleanup:
            cleanup.execute(
                text("DELETE FROM lodge_private.network_analysis_changes WHERE project_id=:p"),
                {"p": project_id},
            )
        engine.dispose()
