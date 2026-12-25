"""Snapshot schema preparation releases each hot FK parent before the next step."""

import threading

import pytest
from alembic import command
from sqlalchemy import Engine, event, text
from sqlalchemy.exc import OperationalError

from backend.migrations import lock_retry
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.historical_access import at_access_revision, migration_config

pytestmark = pytest.mark.integration


@at_access_revision("0740")
def test_pipeline_snapshot_fk_retries_and_resumes_prepared_schema(
    owner_engine, access_fixture, monkeypatch
):
    config = migration_config(owner_engine)
    retry = lock_retry.execute_with_lock_retries

    def two_attempts(operations, steps):
        return retry(operations, steps, attempts=2, pause_seconds=0.02)

    monkeypatch.setattr(lock_retry, "execute_with_lock_retries", two_attempts)
    reached = threading.Event()
    attempts, errors = [], []

    def before_execute(connection, cursor, statement, parameters, context, executemany):
        if statement.lstrip().startswith("DO $snapshot_foreign_key$") and (
            "REFERENCES public.managed_pipeline_runs(" in statement
        ):
            attempts.append(statement)
            reached.set()

    def upgrade():
        try:
            command.upgrade(config, "0741")
        except Exception as exc:
            errors.append(exc)

    event.listen(Engine, "before_cursor_execute", before_execute)
    writer = owner_engine.connect()
    writer.begin()
    writer.execute(text("LOCK TABLE managed_pipeline_runs IN ROW EXCLUSIVE MODE"))
    worker = threading.Thread(target=upgrade)
    try:
        worker.start()
        assert reached.wait(10)
        assert worker.is_alive()
        with owner_engine.begin() as probe:
            probe.execute(text("LOCK TABLE projects IN ACCESS EXCLUSIVE MODE NOWAIT"))
        worker.join(10)
        assert not worker.is_alive()
        assert len(errors) == 1 and isinstance(errors[0], OperationalError)
        assert errors[0].orig.pgcode == "55P03"
        assert len(attempts) == 2
    finally:
        writer.close()
        worker.join(10)
        event.remove(Engine, "before_cursor_execute", before_execute)
    with owner_engine.connect() as check:
        assert check.scalar(text("SELECT version_num FROM alembic_version")) == "0740"
        assert (
            check.scalar(text("SELECT count(*) FROM lodge_private.pipeline_snapshot_preparation"))
            == 1
        )
        original = check.scalar(
            text("SELECT 'lodge_private.pipeline_snapshot_evidence'::regclass::oid")
        )
    command.upgrade(config, "0741")
    with owner_engine.connect() as check:
        assert check.scalar(text("SELECT version_num FROM alembic_version")) == "0741"
        assert (
            check.scalar(text("SELECT 'lodge_private.pipeline_snapshot_evidence'::regclass::oid"))
            == original
        )
        assert (
            check.scalar(
                text(
                    "SELECT count(*) FROM pg_constraint WHERE conrelid="
                    "'lodge_private.pipeline_snapshot_evidence'::regclass AND contype='f'"
                )
            )
            == 6
        )
