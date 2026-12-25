"""Writers in one project share its table-storage lock; cleanup still excludes them.

See ``backend/migrations/sql/0772_table_storage_shared_writer_lock.sql``.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pandas as pd
import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlmodel import Session

import backend.core.tables.ingestion.core as ingestion
import backend.core.tables.ingestion.publication as publication
from backend.core.middleware.principal_context import principal_scope
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import STORAGE_FORMAT_NATIVE, DataTable
from backend.modules import versions
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.tests.support.database_fixtures import FIXTURE_READER, ensure_fixture_reader

pytestmark = pytest.mark.unit

_PRINCIPAL = FIXTURE_READER


@pytest.fixture(autouse=True)
def _canonical_storage(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    storage = LocalFilesystemBackend(tmp_path / "canonical")
    monkeypatch.setattr("backend.core.tables.storage.parquet._get_backend", lambda: storage)
    monkeypatch.setattr(
        "backend.core.tables.ingestion.core.resolve_new_table_storage_format",
        lambda: STORAGE_FORMAT_NATIVE,
    )


def _frame(label: str) -> pd.DataFrame:
    return pd.DataFrame([{"id": index, "name": f"{label}-{index}"} for index in range(3)])


def _committed_project(engine) -> Project:
    """A project other connections can see: the per-test session never commits."""

    with Session(engine) as session:
        owner = User(
            id=uuid.uuid4(),
            email=f"lock-{uuid.uuid4().hex[:8]}@test.local",
            display_name="lock",
            hashed_password="unused",
            is_active=True,
        )
        session.add(owner)
        session.commit()
        project = Project(id=uuid.uuid4(), name="Concurrent writers", owner_id=owner.id)
        session.add(project)
        session.commit()
        session.refresh(project)
        return project


def test_a_writer_commits_while_another_holds_the_project_open(engine, owner_engine) -> None:
    ensure_fixture_reader(owner_engine)
    with principal_scope(_PRINCIPAL):
        project = _committed_project(engine)
        with Session(engine) as session:
            players, contracts = (
                create_table_from_dataframe(session, project.id, name, _frame(name)).id
                for name in ("players", "contracts")
            )

        # A long transaction that has touched the project's table storage, as
        # a sync batch or materialization phase does, and has not committed.
        with Session(engine) as holder:
            holder.get(DataTable, players).display_name = "players (syncing)"
            holder.flush()

            with Session(engine) as writer:
                writer.execute(text("SET lock_timeout = '500ms'"))
                create_table_from_dataframe(
                    writer,
                    project.id,
                    "contracts",
                    _frame("contracts-v2"),
                    target_datatable_id=contracts,
                )
            holder.rollback()


def _try_lock(connection, function: str, project_id: uuid.UUID) -> bool:
    connection.execute(text("SET LOCAL lock_timeout = '100ms'"))
    try:
        connection.execute(
            text(f"SELECT lodge_private.{function}(CAST(:p AS uuid))"), {"p": str(project_id)}
        )
    except OperationalError:
        return False
    return True


@pytest.mark.parametrize(
    "held,requested,granted",
    [
        ("table_storage_lock", "table_storage_lock", True),
        ("table_storage_lock", "table_storage_cleanup_lock", False),
        ("table_storage_cleanup_lock", "table_storage_lock", False),
    ],
)
def test_only_cleanup_excludes_writers(owner_engine, held, requested, granted) -> None:
    project_id = uuid.uuid4()
    with owner_engine.connect() as holder, holder.begin():
        assert _try_lock(holder, held, project_id)

        with owner_engine.connect() as other, other.begin():
            assert _try_lock(other, requested, project_id) is granted


_DEADLOCK = OperationalError("INSERT INTO asset_versions", {}, SimpleNamespace(pgcode="40P01"))


@pytest.fixture
def table(db_session: Session, project: Project) -> DataTable:
    return create_table_from_dataframe(db_session, project.id, "roster", _frame("first"))


def test_a_deadlocked_version_snapshot_retries(
    db_session: Session, table: DataTable, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = versions.snapshot_datatable
    calls = []

    def deadlock_once(session, datatable_id, *, label):
        calls.append(label)
        if len(calls) == 1:
            raise _DEADLOCK
        return real(session, datatable_id, label=label)

    monkeypatch.setattr(versions, "snapshot_datatable", deadlock_once)
    monkeypatch.setattr(publication.time, "sleep", lambda _seconds: None)

    ingestion._record_version_snapshot(db_session, table, label="retry")

    assert calls == ["retry", "retry"]


def test_a_version_snapshot_failure_fails_the_write(
    db_session: Session, table: DataTable, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(session, datatable_id, *, label):
        raise RuntimeError("snapshot builder failed")

    monkeypatch.setattr(versions, "snapshot_datatable", broken)

    with pytest.raises(RuntimeError, match="snapshot builder failed"):
        ingestion._record_version_snapshot(db_session, table, label="broken")
