"""A live preview shows the rows that arrived last, not the rows stored last."""

from __future__ import annotations

import uuid

import pandas as pd
import pytest
from sqlmodel import Session

from backend.api.tables.preview.recent import _range_start, recent_rows
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.core.tables.transactions import commit_append, commit_upsert
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.object_storage.local import LocalFilesystemBackend

pytestmark = [
    pytest.mark.integration,
    pytest.mark.usefixtures("native_scratch_for_small_tests", "redis_client"),
]


def _frame(start: int, count: int) -> pd.DataFrame:
    rows = [{"seq": index, "label": f"m{index}"} for index in range(start, start + count)]
    return pd.DataFrame(rows)


@pytest.fixture(autouse=True)
def _project_tenant(project: Project):
    from backend.core.middleware.tenant_context import tenant_scope

    with tenant_scope(project.tenant_id):
        yield


@pytest.fixture
def table(db_session: Session, project: Project, monkeypatch, tmp_path) -> DataTable:
    monkeypatch.setattr("backend.config.settings.new_table_storage_format", "native")
    store = LocalFilesystemBackend(tmp_path)
    monkeypatch.setattr("backend.modules.object_storage.factory.get_object_storage", lambda: store)
    created = create_table_from_dataframe(
        session=db_session,
        project_id=project.id,
        display_name="Gateway: Machine readings",
        df=_frame(0, 4),
        source_filename="machine-telemetry:test:machines",
    )
    db_session.commit()
    db_session.refresh(created)
    return created


def _append(session: Session, table: DataTable, frame: pd.DataFrame) -> None:
    commit_append(
        session,
        datatable_id=table.id,
        df=frame,
        schema_snapshot=list(table.columns or []),
        idempotency_key=str(uuid.uuid4()),
        enqueue_compaction=False,
    )
    session.commit()
    session.refresh(table)


def test_newest_rows_come_from_the_latest_appends_newest_first(
    db_session: Session, table: DataTable
) -> None:
    for start in (4, 7, 10):
        _append(db_session, table, _frame(start, 3))

    rows, exact = recent_rows(db_session, table, 5)

    assert exact is True
    assert [row["seq"] for row in rows] == [12, 11, 10, 9, 8]
    assert all(not key.startswith("__") for row in rows for key in row)


def test_rows_older_than_the_appends_fill_the_rest_from_the_base_snapshot(
    db_session: Session, table: DataTable
) -> None:
    _append(db_session, table, _frame(4, 2))

    rows, exact = recent_rows(db_session, table, 5)

    assert exact is True
    assert len(rows) == 5
    assert [row["seq"] for row in rows[:2]] == [5, 4]
    # The snapshot's own row order is not arrival order; only membership is known.
    older = [row["seq"] for row in rows[2:]]
    assert len(set(older)) == 3 and set(older) <= {0, 1, 2, 3}


def test_a_table_written_in_one_snapshot_returns_its_rows_which_arrived_together(
    db_session: Session, table: DataTable
) -> None:
    rows, exact = recent_rows(db_session, table, 10)

    assert exact is True
    assert sorted(row["seq"] for row in rows) == [0, 1, 2, 3]


def test_history_older_than_an_upsert_is_reported_as_stored_order(
    db_session: Session, table: DataTable
) -> None:
    commit_upsert(
        db_session,
        datatable_id=table.id,
        df=_frame(0, 1),
        key_columns=["seq"],
        schema_snapshot=list(table.columns or []),
        idempotency_key=str(uuid.uuid4()),
    )
    db_session.commit()
    db_session.refresh(table)
    _append(db_session, table, _frame(4, 1))

    rows, exact = recent_rows(db_session, table, 3)

    assert exact is False
    assert rows[0]["seq"] == 4
    assert len(rows) == 3


def test_the_history_walk_stops_at_the_first_non_append() -> None:
    a, b, c, d = (uuid.uuid4() for _ in range(4))
    history = [(a, "append", 3), (b, "append", 3), (c, "upsert", 10), (d, "snapshot", 4)]

    assert _range_start(history, 5) == c
    assert _range_start(history, 2) == b
    assert _range_start(history, 50) == c
    assert _range_start([(a, "append", 3)], 50) is None


def test_only_project_members_can_read_recent_rows(
    admin_client, normal_user, table: DataTable
) -> None:
    from backend.tests.conftest import _token_for

    path = f"/api/tables/{table.id}/recent-rows"
    response = admin_client.get(path)
    assert response.status_code == 200
    assert response.json()["total_rows"] is None
    admin_client.headers.update({"Authorization": f"Bearer {_token_for(normal_user)}"})
    assert admin_client.get(path).status_code == 404
