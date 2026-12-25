"""Execute both connectors through the real governed table storage path."""

import json
from contextlib import nullcontext
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlmodel import Session, select

from backend.config import settings
from backend.core.connectors.sources import manufacturing_api
from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.epicor import EpicorSource
from backend.core.connectors.sources.paperless_parts import PaperlessPartsSource
from backend.core.tables.duckdb.single import read_datatable_rows
from backend.models.tables.data_tables import DataTable

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["epicor", "paperless_parts"])
async def test_sync_replay_updates_rows_and_preserves_connector_provenance(
    kind,
    db_session,
    session_factory,
    connector,
    monkeypatch,
    tmp_path,
):
    monkeypatch.setattr(settings, "object_storage_local_root", str(tmp_path))
    connection = db_session.connection()
    monkeypatch.setattr(
        "backend.core.db.session._session_factory",
        lambda: Session(bind=connection, join_transaction_mode="create_savepoint"),
    )
    for name in ("resource_operation", "storage_capacity", "storage_release"):
        monkeypatch.setattr(
            f"backend.core.tables.iceberg.metered_fileio.{name}",
            lambda **kw: nullcontext(),
        )
    # Only upstream HTTP is substituted; parsing, streaming, schema creation,
    # tenant-scoped table transactions, and reads execute the actual code.
    monkeypatch.setattr(manufacturing_api, "is_public_http_url", lambda _: True)
    payloads = [{"number": 1, "status": "pending", "items": [{"quantity": 2}]}]

    def fetch(url, **kwargs):
        assert kwargs["authorizer"](url)
        assert kwargs["method"] == "GET"
        if kind == "epicor":
            skip = int(parse_qs(urlsplit(url).query)["$skip"][0])
            payload = {"value": payloads[skip : skip + 1]}
        elif url.endswith("/new"):
            payload = [r["number"] for r in payloads]
        else:
            payload = next(r for r in payloads if str(r["number"]) == url.rsplit("/", 1)[1])
        return SimpleNamespace(
            status=200, body=json.dumps(payload).encode(), headers={}, truncated=False
        )

    monkeypatch.setattr(manufacturing_api, "fetch", fetch)
    connector.connector_type = kind
    db_session.add(connector)
    db_session.commit()

    def make_source():
        if kind == "epicor":
            source = EpicorSource(
                {"api_key": "fixture-key", "username": "fixture", "password": "fixture"},
                {
                    "baq_url": "https://erp.example.com/api/v2/odata/C/BaqSvc/Q/Data",
                    "primary_keys": ["number"],
                },
            )
        else:
            source = PaperlessPartsSource({"api_token": "fixture-token"}, {"streams": ["orders"]})
        source.bind_runtime(session_factory=session_factory, connector=connector)
        return source

    first_id = None
    for run in range(3):
        source = make_source()
        assert source.check_connection() == (True, None)
        for stream in source.streams():
            _ = [r async for r in stream.read_records(SyncMode.INCREMENTAL)]
        summary = source.finalize_sync(
            session_factory=session_factory, connector=connector, processed_document_ids=[]
        )
        db_session.expire_all()
        table = db_session.scalars(
            select(DataTable).where(
                DataTable.connector_config_id == connector.id,
            )
        ).one()
        assert table.project_id == connector.project_id
        assert table.tenant_id == connector.tenant_id
        assert table.source_path == source.source_path(source.stream_names[0])
        assert summary[kind]["tables"][0]["id"] == str(table.id)
        assert table.live_transaction_id is not None
        if first_id is None:
            first_id = table.id
        assert table.id == first_id
        rows = read_datatable_rows(db_session, table).rows
        assert len(rows) == (1 if run == 0 else 2)
        first = next(row for row in rows if row["number"] == 1)
        assert first["status"] == ("pending" if run == 0 else "completed")
        assert json.loads(first["items"]) == [{"quantity": 2}]
        payloads = [
            {"number": 1, "status": "completed", "items": [{"quantity": 2}]},
            {"number": 2, "status": "pending", "items": []},
        ]
