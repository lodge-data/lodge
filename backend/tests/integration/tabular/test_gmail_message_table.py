"""The Gmail messages table persists and upserts with only the Gmail API substituted."""

import asyncio
import json
from contextlib import nullcontext
from typing import Any

import pytest
from sqlmodel import Session, select

from backend.config import settings
from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.gmail import GmailSource
from backend.core.connectors.sources.gmail import messages as gmail_messages
from backend.core.tables.duckdb.single import read_datatable_rows
from backend.models.tables.data_tables import DataTable

pytestmark = pytest.mark.integration


def _thread(thread_id: str, labels: dict[str, list[str]]) -> dict[str, Any]:
    return {
        "id": thread_id,
        "historyId": "1",
        "messages": [
            {
                "id": message_id,
                "threadId": thread_id,
                "labelIds": message_labels,
                "snippet": f"Preview {message_id}",
                "internalDate": "1778594400000",
                "payload": {
                    "mimeType": "text/plain",
                    "headers": [
                        {"name": "From", "value": "Alice <ALICE@example.com>"},
                        {"name": "To", "value": "bob@example.com"},
                        {"name": "Subject", "value": f"About {thread_id}"},
                    ],
                    "body": {"data": "Ym9keSB0ZXh0"},
                },
            }
            for message_id, message_labels in labels.items()
        ],
    }


def _sync(
    source: GmailSource, mailbox: dict[str, dict[str, list[str]]], session_factory, connector
):
    def fetch(spec: Any, *, cursor: str | None) -> dict[str, Any]:
        assert spec.method == "GET"
        if spec.name == "threads":
            return {"threads": [{"id": thread_id} for thread_id in mailbox]}
        thread_id = spec.url.rsplit("/", 1)[1]
        return _thread(thread_id, mailbox[thread_id])

    source._fetch_page = fetch  # type: ignore[method-assign]
    source.bind_runtime(session_factory=session_factory, connector=connector)
    for stream in source.streams():
        asyncio.run(_drain(stream))
    return source.finalize_sync(
        session_factory=session_factory, connector=connector, processed_document_ids=[]
    )


async def _drain(stream) -> None:
    async for _ in stream.read_records(SyncMode.INCREMENTAL):
        pass


def test_gmail_messages_table_upserts_by_message_id(
    db_session, session_factory, connector, monkeypatch, tmp_path
):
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
    # Two rows per batch, so one sync writes the table and then upserts into it.
    monkeypatch.setattr(gmail_messages, "_FLUSH_ROWS", 2)
    connector.connector_type = "gmail"
    db_session.add(connector)
    db_session.commit()

    first = _sync(
        GmailSource({"access_token": "fixture"}, {}),
        {"t1": {"m1": ["INBOX"], "m2": ["SENT"]}, "t2": {"m3": ["INBOX"]}},
        session_factory,
        connector,
    )
    second = _sync(
        GmailSource({"access_token": "fixture"}, {}),
        {"t1": {"m1": ["INBOX", "STARRED"], "m2": ["SENT"]}, "t3": {"m4": ["SENT"]}},
        session_factory,
        connector,
    )

    db_session.expire_all()
    table = db_session.scalars(
        select(DataTable).where(
            DataTable.connector_config_id == connector.id,
            DataTable.source_path == "gmail:messages",
        )
    ).one()
    assert table.display_name == "Gmail messages"
    assert table.pk_columns == ["message_id"]
    column_types = {
        column["name"]: column["type"]
        for column in table.columns
        if not column["name"].startswith("__")
    }
    assert column_types == {
        "message_id": "TEXT",
        "thread_id": "TEXT",
        "internal_date": "TEXT",
        "from_email": "TEXT",
        "from_name": "TEXT",
        "to_emails": "TEXT",
        "cc_emails": "TEXT",
        "subject": "TEXT",
        "label_ids": "TEXT",
        "is_sent": "BOOLEAN",
        "snippet": "TEXT",
        "permalink": "TEXT",
    }
    assert first["gmail"]["tables"][0]["id"] == str(table.id)
    assert first["gmail"]["tables"][0]["rows"] == 3
    assert second["gmail"]["tables"][0]["id"] == str(table.id)
    rows = {row["message_id"]: row for row in read_datatable_rows(db_session, table).rows}
    assert sorted(rows) == ["m1", "m2", "m3", "m4"]
    assert json.loads(rows["m1"]["label_ids"]) == ["INBOX", "STARRED"]
    assert rows["m2"]["is_sent"] is True
    assert rows["m3"]["is_sent"] is False
    assert rows["m4"]["from_email"] == "alice@example.com"
    assert rows["m4"]["from_name"] == "Alice"
    assert rows["m4"]["internal_date"] == "2026-05-12T14:00:00+00:00"
    assert rows["m4"]["permalink"] == "https://mail.google.com/mail/u/0/#all/t3"
    assert all("body text" not in json.dumps(row, default=str) for row in rows.values())
