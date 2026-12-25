"""Live source rows must not bypass table row or column policy."""

from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.connectors.providers.google_drive.sheets_rows import Tab
from backend.core.connectors.security.crypto import encrypt_credentials
from backend.models.access.users import User
from backend.models.connectors.configs import ConnectorConfig
from backend.models.tables.data_tables import DataTable
from backend.tests.conftest import _token_for
from backend.tests.integration.tabular.test_governed_table_reader import World
from backend.tests.integration.tabular.test_governed_table_reader import access_fixture as access_fixture
from backend.tests.integration.tabular.test_governed_table_reader import iceberg_catalog as iceberg_catalog
from backend.tests.integration.tabular.test_governed_table_reader import native_storage as native_storage
from backend.tests.integration.tabular.test_governed_table_reader import world as world

pytestmark = pytest.mark.integration
MODULE = "backend.api.tables.live_source"


@pytest.mark.parametrize("hidden", ["row", "column"])
def test_live_source_requires_complete_current_table_access(
    world: World, client, monkeypatch, hidden
):
    w = world
    w.grant(w.f.first)
    with Session(w.owner_engine) as session:
        connector = ConnectorConfig(
            project_id=w.f.project,
            tenant_id=w.f.tenant,
            connector_type="google_drive",
            display_name="Read connection",
            credentials_encrypted=encrypt_credentials({"token": "fake"}),
            status="active",
        )
        session.add(connector)
        session.flush()
        table = session.get(DataTable, w.table_id)
        table.connector_config_id = connector.id
        table.source_path = "sheet-1#sheet=Contacts"
        if hidden == "column":
            session.execute(
                text(
                    "INSERT INTO access_column_requirements(tenant_id,project_id,datatable_id,"
                    "column_name,access_tuple_id) VALUES(:t,:p,:table,'name',:required)"
                ),
                {"t": w.f.tenant, "p": w.f.project, "table": w.table_id, "required": w.second},
            )
        session.commit()
        actor = session.get(User, w.f.principal.principal_id)
        assert actor is not None
        headers = {"Authorization": "Bearer " + _token_for(actor), "X-Tenant-Id": str(w.f.tenant)}
    monkeypatch.setattr(f"{MODULE}.get_session", lambda: Session(w.engine))
    calls = []
    monkeypatch.setattr(
        f"{MODULE}.write_connection",
        lambda *args: calls.append("read") or SimpleNamespace(config={}),
    )
    monkeypatch.setattr(f"{MODULE}._token_for_connection", lambda *args: "token")
    monkeypatch.setattr(f"{MODULE}.file_in_selection", lambda *args: True)
    tab = Tab(
        {
            "properties": {"sheetId": 1, "title": "Contacts"},
            "data": [
                {
                    "rowData": [
                        {
                            "values": [
                                {"formattedValue": "id"},
                                {"formattedValue": "score"},
                                {"formattedValue": "name"},
                            ]
                        },
                        {
                            "values": [
                                {"formattedValue": "1"},
                                {"formattedValue": "10"},
                                {"formattedValue": "secret"},
                            ]
                        },
                    ]
                }
            ],
        }
    )
    monkeypatch.setattr(f"{MODULE}._read", lambda *args: {"Contacts": tab})
    url = f"/api/tables/{w.table_id}/live-source-row"
    body = {"key_column": "id", "key_value": "1"}
    denied = client.post(url, json=body, headers=headers)
    assert denied.status_code == 404, denied.text
    assert calls == []
    w.grant(w.f.first, w.f.second)
    allowed = client.post(url, json=body, headers=headers)
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["name"] == "secret"
