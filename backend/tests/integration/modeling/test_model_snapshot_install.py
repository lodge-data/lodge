"""Model receipt migrations release live project locks on retry and resume."""

import threading

import pytest
from alembic import command
from sqlalchemy import Engine, event, text
from sqlalchemy.exc import OperationalError

from backend.migrations import lock_retry
from backend.tests.support.historical_access import at_access_revision, migration_config

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    "predecessor,target,table,constraint",
    [
        ("0742", "0743", "model_snapshot_receipts", "model_snapshot_project"),
        ("0746", "0747", "model_history_promotions", "model_history_promotion_project"),
    ],
)
@at_access_revision("0742")
def test_model_snapshot_fk_retry_preserves_private_preparation(
    owner_engine, monkeypatch, predecessor, target, table, constraint
):
    config = migration_config(owner_engine)
    if predecessor != "0742":
        command.upgrade(config, predecessor)
    retry = lock_retry.execute_with_lock_retries
    monkeypatch.setattr(
        lock_retry,
        "execute_with_lock_retries",
        lambda operations, steps: retry(operations, steps, attempts=2, pause_seconds=0.02),
    )
    reached = threading.Event()
    attempts, errors = [], []

    def before_execute(connection, cursor, statement, parameters, context, executemany):
        if statement.lstrip().startswith("DO $fk$") and constraint in statement:
            attempts.append(statement)
            reached.set()

    def upgrade():
        try:
            command.upgrade(config, target)
        except Exception as exc:
            errors.append(exc)

    event.listen(Engine, "before_cursor_execute", before_execute)
    writer = owner_engine.connect()
    writer.begin()
    writer.execute(text("LOCK TABLE projects IN ROW EXCLUSIVE MODE"))
    worker = threading.Thread(target=upgrade)
    try:
        worker.start()
        assert reached.wait(10)
        with owner_engine.begin() as reader:
            reader.execute(text("SET LOCAL statement_timeout='500ms'"))
            reader.execute(text("SELECT count(*) FROM projects"))
            reader.execute(text("SELECT count(*) FROM model_runs"))
        worker.join(10)
        assert not worker.is_alive()
        assert len(attempts) == 2
        assert len(errors) == 1 and isinstance(errors[0], OperationalError)
        assert errors[0].orig.pgcode == "55P03"
    finally:
        writer.close()
        worker.join(10)
        event.remove(Engine, "before_cursor_execute", before_execute)
    with owner_engine.connect() as check:
        original = check.scalar(
            text("SELECT to_regclass(:table)::oid"), {"table": "lodge_private." + table}
        )
        assert check.scalar(text("SELECT version_num FROM alembic_version")) == predecessor
    command.upgrade(config, target)
    with owner_engine.connect() as check:
        assert (
            check.scalar(
                text("SELECT to_regclass(:table)::oid"), {"table": "lodge_private." + table}
            )
            == original
        )
        assert check.scalar(text("SELECT version_num FROM alembic_version")) == target
