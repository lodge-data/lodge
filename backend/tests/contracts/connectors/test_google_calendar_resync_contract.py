"""A full calendar resync cancels events the committed table still shows as active."""

from contextlib import nullcontext

import pytest
from sqlmodel import Session

from backend.config import settings
from backend.core.connectors.sources.google_calendar import (
    EVENTS_PATH,
    active_rows_missing,
    stored_names,
)
from backend.core.connectors.sources.tabular_sync import commit_tabular_table

pytestmark = pytest.mark.integration


@pytest.fixture
def table_runtime(db_session, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "object_storage_local_root", str(tmp_path))
    connection = db_session.connection()
    monkeypatch.setattr(
        "backend.core.db.session._session_factory",
        lambda: Session(bind=connection, join_transaction_mode="create_savepoint"),
    )
    for name in ("resource_operation", "storage_capacity", "storage_release"):
        monkeypatch.setattr(
            f"backend.core.tables.iceberg.metered_fileio.{name}", lambda **kw: nullcontext()
        )


def commit(session_factory, connector, rows):
    return commit_tabular_table(
        session_factory=session_factory,
        connector=connector,
        rows=[stored_names(row) for row in rows],
        display_name="Google Calendar events",
        source_path=EVENTS_PATH,
        key_columns=["calendar_id", "id"],
    )


def test_resync_tombstones_only_vanished_active_events(
    table_runtime, db_session, session_factory, connector
):
    connector.connector_type = "google_calendar"
    db_session.add(connector)
    db_session.commit()
    commit(
        session_factory,
        connector,
        [
            {"calendar_id": "games", "id": "kept", "status": "confirmed", "htmlLink": "a"},
            {"calendar_id": "games", "id": "gone", "status": "confirmed", "htmlLink": "b"},
            {"calendar_id": "games", "id": "done", "status": "cancelled", "htmlLink": "c"},
            {"calendar_id": "other", "id": "elsewhere", "status": "confirmed", "htmlLink": "d"},
        ],
    )

    missing = active_rows_missing(session_factory, connector, "games", {"kept"})

    assert [(row["id"], row["status"], row["htmllink"]) for row in missing] == [
        ("gone", "cancelled", "b")
    ]
    assert missing[0]["removed_after_full_resync"] is True
    summary = commit(
        session_factory,
        connector,
        [{"calendar_id": "games", "id": "kept", "status": "confirmed", "htmlLink": "a2"}, *missing],
    )
    assert summary["rows"] == 2


def test_resync_without_a_table_has_nothing_to_cancel(table_runtime, session_factory, connector):
    assert active_rows_missing(session_factory, connector, "games", set()) == []
