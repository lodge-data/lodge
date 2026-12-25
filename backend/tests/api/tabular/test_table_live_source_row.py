"""The live source row is constrained by table, policy and connection access."""

from types import SimpleNamespace
from uuid import uuid4

import pytest

from backend.core.connectors.providers.google_drive.sheets_rows import Tab
from backend.core.connectors.writers import ConnectorWriteError
from backend.core.tables.access.governor import CompleteCopyRefused
from backend.models.tables.data_tables import DataTable
from backend.tests.unit.operations.test_connector_writeback import make_connection

MODULE = "backend.api.tables.live_source"
pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def make_table(db_session, project):
    connection = make_connection(db_session, project, connector_type="google_drive")
    table = DataTable(
        project_id=project.id,
        tenant_id=project.tenant_id,
        display_name="Contacts",
        pg_table_name=f"data_{project.id.hex[:8]}_contacts",
        columns=[{"name": "contact_id", "type": "TEXT"}, {"name": "stage", "type": "TEXT"}],
        source_filename="contacts.xlsx#Contacts",
        source_path="sheet-1#sheet=Contacts",
        connector_config_id=connection.id,
    )
    db_session.add(table)
    db_session.commit()
    return table


def sheet(headers=("Contact ID", "Stage"), rows=(("C1", "New"),)):
    return Tab(
        {
            "properties": {"sheetId": 1, "title": "Contacts"},
            "data": [
                {
                    "rowData": [
                        {"values": [{"formattedValue": x} for x in row]} for row in (headers, *rows)
                    ]
                }
            ],
        }
    )


def setup_provider(monkeypatch, tab=None):
    calls = []

    def connection(context, provider, action):
        calls.append((context.actor_id, action))
        return SimpleNamespace(config={"file_ids": ["sheet-1"]})

    monkeypatch.setattr(f"{MODULE}.write_connection", connection)
    monkeypatch.setattr(f"{MODULE}._token_for_connection", lambda connection, action: "token")
    monkeypatch.setattr(f"{MODULE}.file_in_selection", lambda *args: True)
    monkeypatch.setattr(f"{MODULE}._read", lambda *args: {"Contacts": tab or sheet()})
    return calls


def read(client, table, project_id=None):
    return client.post(
        f"/api/tables/{table.id}/live-source-row",
        params={"project_id": str(project_id or table.project_id)},
        json={"key_column": "Contact ID", "key_value": "C1"},
    )


def test_live_read_returns_current_source_and_checks_caller(
    admin_client, db_session, project, monkeypatch
):
    table = make_table(db_session, project)
    calls = setup_provider(monkeypatch)
    response = read(admin_client, table)
    assert response.status_code == 200, response.text
    assert response.json() == {"Contact ID": "C1", "Stage": "New"}
    assert calls == [(str(project.owner_id), "read")]


def test_restricted_table_is_refused_before_contacting_provider(
    admin_client, db_session, project, monkeypatch
):
    table = make_table(db_session, project)
    calls = setup_provider(monkeypatch)

    def refuse(*args):
        raise CompleteCopyRefused("restricted")

    monkeypatch.setattr(f"{MODULE}.ReadGovernor.for_complete_copy", refuse)
    assert read(admin_client, table).status_code == 404
    assert calls == []


def test_changed_schema_and_ambiguous_keys_fail_closed(
    admin_client, db_session, project, monkeypatch
):
    table = make_table(db_session, project)
    setup_provider(monkeypatch, sheet(headers=("Contact ID", "Private")))
    assert read(admin_client, table).status_code == 409
    setup_provider(monkeypatch, sheet(rows=(("C1", "A"), ("C1", "B"))))
    assert read(admin_client, table).status_code == 409
    setup_provider(monkeypatch, sheet(rows=(("C1", "A", "unlabeled value"),)))
    assert read(admin_client, table).status_code == 409


def test_connection_denial_cannot_disclose_the_row(admin_client, db_session, project, monkeypatch):
    table = make_table(db_session, project)
    setup_provider(monkeypatch)

    def refuse(*args):
        raise ConnectorWriteError("connection denied", status_code=403)

    monkeypatch.setattr(f"{MODULE}.write_connection", refuse)
    assert read(admin_client, table).status_code == 403


def test_other_project_cannot_read_before_provider_access(
    admin_client, db_session, project, monkeypatch
):
    table = make_table(db_session, project)
    calls = setup_provider(monkeypatch)
    assert read(admin_client, table, uuid4()).status_code == 404
    assert calls == []
