"""Real table persistence and replay with only provider HTTP substituted."""

import json
import uuid
from contextlib import nullcontext
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest
from sqlmodel import Session, select

from backend.config import settings
from backend.core.connectors.security.accounts import load_connector_credentials
from backend.core.connectors.security.crypto import decrypt_credentials
from backend.core.connectors.sources import manufacturing_api
from backend.core.connectors.sources.asana import AsanaSource
from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.jira import JiraSource
from backend.core.connectors.sources.slack import SlackSource
from backend.core.tables.duckdb.single import read_datatable_rows
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["jira", "asana", "slack"])
async def test_collaboration_tables_replay_updates_and_isolate_projects(
    kind, db_session, session_factory, connector, monkeypatch, tmp_path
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
        assert kwargs["method"] == "GET"
        assert kwargs["max_redirects"] == 0
        path = urlsplit(url).path
        if kind == "jira":
            if path.endswith("/project/TEST"):
                payload = {"key": "TEST"}
            elif path.endswith("/comment"):
                payload = {"comments": [{"id": "10", "body": revision}], "startAt": 0, "total": 1}
            else:
                payload = {
                    "issues": [
                        {
                            "id": "1",
                            "key": "TEST-1",
                            "fields": {"project": {"key": "TEST"}, "summary": revision},
                        }
                    ],
                    "isLast": True,
                }
        elif kind == "asana":
            if path.endswith("/projects/1"):
                payload = {
                    "data": {
                        "gid": "1",
                        "name": "Board",
                        "workspace": {"gid": "5"},
                        "members": [{"gid": "7", "name": "Fixture"}],
                    }
                }
            elif path.endswith("/workspaces/5"):
                payload = {"data": {"gid": "5", "is_organization": True}}
            elif path.endswith("/workspaces/5/users"):
                payload = {"data": [{"gid": "7", "name": "Fixture"}], "next_page": None}
            elif path.endswith("/workspaces/5/teams"):
                payload = {"data": [{"gid": "50", "name": "Engineering"}], "next_page": None}
            elif path.endswith("/teams/50/team_memberships"):
                # The person leaves the team after the first sync.
                members = [{"user": {"gid": "7"}, "is_admin": True}]
                payload = {"data": members if revision == "before" else [], "next_page": None}
            elif path.endswith("/projects/1/tasks"):
                payload = {"data": [{"gid": "10"}], "next_page": None}
            elif path.endswith("/tasks/10"):
                payload = {"data": {"gid": "10", "name": revision, "notes": "all notes"}}
            elif path.endswith("/stories"):
                payload = {"data": [{"gid": "100", "text": revision}], "next_page": None}
            else:
                assert path.endswith("/subtasks")
                payload = {"data": [], "next_page": None}
        else:
            payload = (
                {"ok": True, "team_id": "T1"}
                if path.endswith("/auth.test")
                else {"ok": True, "messages": [{"ts": "1.000001", "text": revision}]}
            )
        return SimpleNamespace(
            status=200, body=json.dumps(payload).encode(), headers={}, truncated=False
        )

    monkeypatch.setattr(manufacturing_api, "fetch", fetch)
    connector.connector_type = kind
    db_session.add(connector)
    db_session.commit()

    def make_source(target):
        if kind == "jira":
            instance = JiraSource(
                {"email": "fixture@example.invalid", "api_token": "fixture"},
                {"site_url": "https://fixture.atlassian.net", "project_keys": ["TEST"]},
            )
        elif kind == "asana":
            instance = AsanaSource({"access_token": "fixture"}, {"project_ids": ["1"]})
        else:
            instance = SlackSource(
                {"access_token": "xoxb-fixture"}, {"workspace_id": "T1", "channel_ids": ["C1"]}
            )
        instance.bind_runtime(session_factory=session_factory, connector=target)
        return instance

    first_table_id = None
    for run in range(3):
        instance = make_source(connector)
        for stream in instance.streams():
            _ = [r async for r in stream.read_records(SyncMode.INCREMENTAL)]
        summary = instance.finalize_sync(
            session_factory=session_factory, connector=connector, processed_document_ids=[]
        )
        db_session.expire_all()
        # Asana also writes a users table; follow the stream under test.
        table = db_session.scalars(
            select(DataTable).where(
                DataTable.connector_config_id == connector.id,
                DataTable.source_path == instance.source_path(instance.STREAM_NAME),
            )
        ).one()
        assert table.project_id == connector.project_id
        assert table.tenant_id == connector.tenant_id
        assert table.source_path == instance.source_path(instance.STREAM_NAME)
        assert table.live_transaction_id is not None
        assert summary[kind]["tables"][0]["id"] == str(table.id)
        if first_table_id is None:
            first_table_id = table.id
        assert table.id == first_table_id
        stored = read_datatable_rows(db_session, table).rows
        assert len(stored) == 1
        record = json.loads(stored[0]["lodge_source_json"])
        assert revision in json.dumps(record)
        if kind == "asana":
            people = read_datatable_rows(
                db_session,
                db_session.scalars(
                    select(DataTable).where(
                        DataTable.connector_config_id == connector.id,
                        DataTable.source_path == instance.source_path(instance.USERS_STREAM),
                    )
                ).one(),
            ).rows
            assert len(people) == 1
            assert json.loads(people[0]["board_gids"]) == ["1"]
            expected = (
                [{"gid": "50", "name": "Engineering", "role": "admin"}]
                if revision == "before"
                else []
            )
            # The rewritten row drops a membership the person no longer has.
            assert json.loads(people[0]["teams"]) == expected
            teams = db_session.scalars(
                select(DataTable).where(
                    DataTable.connector_config_id == connector.id,
                    DataTable.source_path == instance.source_path(instance.TEAMS_STREAM),
                )
            ).one()
            assert teams.display_name == "Asana teams"
            assert [r["gid"] for r in read_datatable_rows(db_session, teams).rows] == ["50"]
            assert "warnings" not in summary
        if kind == "slack":
            assert stored[0]["ts"] == "1.000001"
            assert table.pk_columns == ["lodge_channel_id", "ts"]
        revision = "after"

    first_project = db_session.get(Project, connector.project_id)
    other_project = Project(
        name="Other collaboration project",
        tenant_id=connector.tenant_id,
        owner_id=first_project.owner_id,
    )
    db_session.add(other_project)
    db_session.flush()
    other = ConnectorConfig(
        project_id=other_project.id,
        tenant_id=connector.tenant_id,
        connector_type=kind,
        credentials_encrypted=connector.credentials_encrypted,
    )
    db_session.add(other)
    db_session.commit()
    revision = "other project"
    instance = make_source(other)
    for stream in instance.streams():
        _ = [r async for r in stream.read_records(SyncMode.INCREMENTAL)]
    db_session.expire_all()
    original = db_session.get(DataTable, first_table_id)
    original_rows = read_datatable_rows(db_session, original).rows
    assert "other project" not in original_rows[0]["lodge_source_json"]
    other_table = db_session.scalars(
        select(DataTable).where(
            DataTable.connector_config_id == other.id,
            DataTable.source_path == instance.source_path(instance.STREAM_NAME),
        )
    ).one()
    assert other_table.id != first_table_id
    assert other_table.project_id == other.project_id
    assert (
        "other project" in read_datatable_rows(db_session, other_table).rows[0]["lodge_source_json"]
    )


@pytest.mark.parametrize("kind", ["jira", "asana", "slack"])
def test_collaboration_creation_uses_encrypted_account_and_safe_response(
    kind, admin_client, admin_user, db_session, project
):
    configs = {
        "jira": {"site_url": "https://fixture.atlassian.net", "project_keys": ["TEST"]},
        "asana": {"project_ids": ["1"]},
        "slack": {"workspace_id": "T1", "channel_ids": ["C1"]},
    }
    credentials = (
        {"email": "fixture@example.invalid", "api_token": "fixture-token"}
        if kind == "jira"
        else {"access_token": "xoxp-fixture" if kind == "slack" else "fixture-token"}
    )
    response = admin_client.post(
        "/api/connectors",
        json={
            "project_id": str(project.id),
            "connector_type": kind,
            "display_name": "Collaboration fixture",
            "config": configs[kind],
            "credentials": credentials,
        },
    )
    assert response.status_code == 200, response.text
    assert "credentials" not in response.json()
    assert "fixture-token" not in response.text and "xoxp-fixture" not in response.text
    record = db_session.get(ConnectorConfig, uuid.UUID(response.json()["id"]))
    assert record.account_id is not None
    assert record.tenant_id == project.tenant_id and record.project_id == project.id
    account = db_session.get(ConnectorAccount, record.account_id)
    assert account.tenant_id == project.tenant_id
    assert decrypt_credentials(account.credentials_encrypted) == credentials
    with pytest.raises(ValueError, match="connection access check"):
        decrypt_credentials(record.credentials_encrypted)
    assert load_connector_credentials(db_session, record, actor_id=str(admin_user.id)) == {
        **credentials,
        "__lodge_actor_id": str(admin_user.id),
        "__lodge_background": False,
    }
