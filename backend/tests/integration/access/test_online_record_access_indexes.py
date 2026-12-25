"""Record index builds must leave ongoing reads and writes available."""

import importlib
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture


def test_record_index_migration_does_not_queue_readers_or_writers(
    owner_engine: Engine, access_fixture: AccessFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    migration = importlib.import_module(
        "backend.migrations.versions.0686_online_record_access_indexes"
    )
    monkeypatch.setattr(migration, "_TABLES", ("entities",))
    with Session(owner_engine) as session:
        first, second = (
            Entity(
                project_id=access_fixture.project,
                tenant_id=access_fixture.tenant,
                entity_type="record",
                canonical_name=name,
            )
            for name in ("Index build blocker", "Concurrent writer")
        )
        session.add_all([first, second])
        session.commit()
        first_id, second_id = first.id, second.id
    with owner_engine.connect() as connection:
        context = MigrationContext.configure(connection)
        with context.begin_transaction(), context.autocommit_block():
            connection.execute(text("DROP INDEX CONCURRENTLY ix_entities_access_tuple"))

    def build() -> None:
        with owner_engine.connect() as connection:
            context = MigrationContext.configure(connection)
            monkeypatch.setattr(migration, "op", Operations(context))
            with context.begin_transaction():
                migration.upgrade()
                migration.upgrade()

    with ThreadPoolExecutor(max_workers=1) as executor, owner_engine.connect() as blocker:
        blocker.execute(
            text("UPDATE entities SET canonical_name = canonical_name WHERE id = :id"),
            {"id": first_id},
        )
        future = executor.submit(build)
        try:
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                with owner_engine.connect() as observer:
                    waiting = observer.scalar(
                        text(
                            "SELECT EXISTS (SELECT 1 FROM pg_stat_progress_create_index "
                            "WHERE relid = 'entities'::regclass)"
                        )
                    )
                if waiting:
                    break
                assert not future.done(), "index build must wait for the existing writer"
                time.sleep(0.01)
            else:
                pytest.fail("index build did not reach the existing writer")
            with owner_engine.begin() as observer:
                observer.execute(text("SET LOCAL statement_timeout = '300ms'"))
                assert observer.scalar(text("SELECT count(*) FROM entities")) >= 2
                assert (
                    observer.execute(
                        text("UPDATE entities SET canonical_name = canonical_name WHERE id = :id"),
                        {"id": second_id},
                    ).rowcount
                    == 1
                )
        finally:
            blocker.rollback()
        future.result(timeout=15)
    with owner_engine.connect() as connection:
        assert connection.scalar(
            text(
                "SELECT indisvalid FROM pg_index "
                "WHERE indexrelid='ix_entities_access_tuple'::regclass"
            )
        )
