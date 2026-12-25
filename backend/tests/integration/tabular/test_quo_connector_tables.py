"""Exercise Quo table persistence, replay and project isolation."""

import json
from contextlib import nullcontext
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest
from sqlmodel import Session, select

from backend.config import settings
from backend.core.connectors.sources import manufacturing_api
from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.quo import QuoSource
from backend.core.tables.duckdb.single import read_datatable_rows
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_quo_replay_preserves_data_and_isolates_projects(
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
    monkeypatch.setattr(manufacturing_api, "is_public_http_url", lambda _: True)
    revision = "before"

    def fetch(url, **kwargs):
        assert kwargs["authorizer"](url)
        assert kwargs["headers"]["Authorization"] == "fixture-key"
        assert kwargs["max_redirects"] == 0
        assert urlsplit(url).path == "/v1/contacts"
        payload = {
            "data": [{"id": "same-id", "notes": revision + "x" * 20000}],
            "nextPageToken": None,
        }
        return SimpleNamespace(
            status=200, body=json.dumps(payload).encode(), headers={}, truncated=False
        )

    monkeypatch.setattr(manufacturing_api, "fetch", fetch)
    connector.connector_type = "quo"
    db_session.add(connector)
    db_session.commit()

    async def sync(target):
        source = QuoSource({"api_key": "fixture-key"}, {})
        source.bind_runtime(session_factory=session_factory, connector=target)
        stream = next(stream for stream in source.streams() if stream.name == "contacts")
        _ = [record async for record in stream.read_records(SyncMode.INCREMENTAL)]
        return db_session.scalars(
            select(DataTable).where(
                DataTable.connector_config_id == target.id,
                DataTable.source_path == "quo:contacts",
            )
        ).one()

    table = await sync(connector)
    first_id = table.id
    revision = "after"
    table = await sync(connector)
    db_session.expire_all()
    assert table.id == first_id
    assert table.project_id == connector.project_id
    assert table.tenant_id == connector.tenant_id
    assert table.live_transaction_id is not None
    row = read_datatable_rows(db_session, table).rows[0]
    assert json.loads(row["lodge_source_json"])["notes"] == "after" + "x" * 20000

    project = db_session.get(Project, connector.project_id)
    other_project = Project(
        name="Other Quo project", tenant_id=connector.tenant_id, owner_id=project.owner_id
    )
    db_session.add(other_project)
    db_session.flush()
    other = ConnectorConfig(
        project_id=other_project.id,
        tenant_id=connector.tenant_id,
        connector_type="quo",
        credentials_encrypted=connector.credentials_encrypted,
    )
    db_session.add(other)
    db_session.commit()
    revision = "other"
    other_table = await sync(other)
    assert other_table.id != first_id
    assert other_table.project_id == other_project.id
    assert json.loads(read_datatable_rows(db_session, table).rows[0]["lodge_source_json"])[
        "notes"
    ].startswith("after")
