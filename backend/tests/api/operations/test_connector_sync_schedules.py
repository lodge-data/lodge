"""The project's sync list: each visible connection with the pipelines that sync it."""

import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import select

from backend.core.connectors.security.crypto import encrypt_credentials
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines.definitions import ManagedPipelineTrigger
from backend.models.projects.members import ProjectMember
from backend.models.tables.data_tables import DataTable
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.conftest import _token_for
from backend.tests.support.pipeline_actors import pipeline_actor_scope  # noqa: F401

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture
def account(db_session, project, admin_user):
    row = ConnectorAccount(
        tenant_id=project.tenant_id,
        owner_user_id=admin_user.id,
        connector_type="github",
        display_name="Engineering",
        credentials_encrypted=encrypt_credentials({"personal_access_token": "test-only-token"}),
        resource_config={"repos": ["example/one", "example/two"]},
    )
    db_session.add(row)
    db_session.commit()
    db_session.refresh(row)
    return row


def _connection(db_session, project, account, name):
    row = ConnectorConfig(
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type=account.connector_type,
        display_name=name,
        account_id=account.id,
        config_json={"repos": ["example/one"]},
        credentials_encrypted=encrypt_credentials({"__lodge_account_id": str(account.id)}),
    )
    db_session.add(row)
    db_session.commit()
    db_session.refresh(row)
    return row


def _pipeline(db_session, project, admin_user, connector, name, triggers):
    from backend.models.pipelines import ManagedPipelineDefinitionCreate
    from backend.modules.managed_pipelines import create_pipeline_definition

    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate.model_validate(
            {
                "project_id": str(project.id),
                "name": name,
                "nodes": [
                    {
                        "node_key": "sync",
                        "node_type": "connector_sync",
                        "display_name": "Sync",
                        "config": {"connector_id": str(connector.id), "dispatch_mode": "pipeline"},
                    }
                ],
                "triggers": triggers,
            }
        ),
        actor_id=admin_user.id,
    )
    db_session.commit()
    return definition


def _table(db_session, project, connector, name, **overrides):
    row = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=name,
        pg_table_name=f"data_test_{uuid.uuid4().hex[:16]}",
        connector_config_id=connector.id,
        source_path=f"Roster.xlsx/{name}",
        row_count=12,
        **overrides,
    )
    db_session.add(row)
    db_session.commit()
    db_session.refresh(row)
    return row


def _schedules(client, project):
    response = client.get("/api/connectors/sync-schedules", params={"project_id": str(project.id)})
    assert response.status_code == 200, response.text
    return response.json()


HOURLY = {
    "trigger_key": "hourly",
    "trigger_type": "interval",
    "display_name": "Every hour",
    "config": {"interval_minutes": 60},
}


@pytest.mark.usefixtures("pipeline_actor_scope")
def test_each_connection_lists_the_pipelines_that_sync_it_with_their_starts(
    admin_client, project, account, db_session, admin_user
):
    synced = _connection(db_session, project, account, "Issues")
    idle = _connection(db_session, project, account, "Archive")
    definition = _pipeline(db_session, project, admin_user, synced, "Hourly issues", [HOURLY])

    body = _schedules(admin_client, project)

    assert body["can_see_pipelines"] is True
    by_id = {row["connector_id"]: row["pipelines"] for row in body["connections"]}
    assert set(by_id) == {str(synced.id), str(idle.id)}
    assert by_id[str(idle.id)] == []
    [pipeline] = by_id[str(synced.id)]
    assert pipeline["id"] == str(definition.id)
    assert pipeline["name"] == "Hourly issues"
    assert pipeline["starts"][0]["next_fire_at"] is not None
    assert [
        (start["trigger_type"], start["enabled"], start["config"]) for start in pipeline["starts"]
    ] == [("interval", True, {"interval_minutes": 60})]


@pytest.mark.usefixtures("pipeline_actor_scope")
def test_only_the_settings_a_schedule_description_reads_are_returned(
    admin_client, project, account, db_session, admin_user
):
    synced = _connection(db_session, project, account, "Issues")
    definition = _pipeline(db_session, project, admin_user, synced, "Issues", [HOURLY])
    trigger = db_session.exec(
        select(ManagedPipelineTrigger).where(ManagedPipelineTrigger.definition_id == definition.id)
    ).one()
    trigger.config = {"interval_minutes": 60, "signing_secret": "never-returned"}
    db_session.add(trigger)
    db_session.commit()

    body = _schedules(admin_client, project)

    [row] = body["connections"]
    assert row["pipelines"][0]["starts"][0]["config"] == {"interval_minutes": 60}
    assert "never-returned" not in str(body)


@pytest.mark.usefixtures("pipeline_actor_scope")
def test_a_start_names_only_connections_the_caller_can_see(
    admin_client, project, account, db_session, admin_user
):
    synced = _connection(db_session, project, account, "Issues")
    upstream = _connection(db_session, project, account, "Releases")
    hidden_id = str(uuid.uuid4())
    for name, followed in (("Follows releases", str(upstream.id)), ("Follows hidden", hidden_id)):
        definition = _pipeline(db_session, project, admin_user, synced, name, [HOURLY])
        trigger = db_session.exec(
            select(ManagedPipelineTrigger).where(
                ManagedPipelineTrigger.definition_id == definition.id
            )
        ).one()
        trigger.trigger_type = "connector_completion"
        trigger.config = {"connector_id": followed}
        db_session.add(trigger)
    db_session.commit()

    body = _schedules(admin_client, project)

    pipelines = {
        pipeline["name"]: pipeline["starts"][0]["config"]
        for row in body["connections"]
        for pipeline in row["pipelines"]
    }
    assert pipelines == {
        "Follows releases": {"connector_id": str(upstream.id)},
        "Follows hidden": {},
    }
    assert hidden_id not in str(body)


def test_a_personal_login_hides_its_connections_from_the_sync_list(
    client, project, account, db_session, normal_user
):
    _connection(db_session, project, account, "Issues")
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="admin", tenant_id=None),
        )
    )
    db_session.commit()
    client.headers.update({"Authorization": f"Bearer {_token_for(normal_user)}"})

    assert _schedules(client, project)["connections"] == []


@pytest.mark.usefixtures("pipeline_actor_scope")
def test_without_pipeline_access_connections_are_listed_but_pipelines_are_not(
    admin_client, project, account, db_session, admin_user, monkeypatch
):
    from backend.api.connectors import sync_schedules

    synced = _connection(db_session, project, account, "Issues")
    _pipeline(db_session, project, admin_user, synced, "Hourly issues", [HOURLY])
    real = sync_schedules.has_capability
    monkeypatch.setattr(
        sync_schedules,
        "has_capability",
        lambda session, project_id, user, capability: (
            capability != "pipeline.read" and real(session, project_id, user, capability)
        ),
    )

    body = _schedules(admin_client, project)

    assert body == {
        "can_see_pipelines": False,
        "connections": [{"connector_id": str(synced.id), "pipelines": [], "tables": []}],
    }


def test_a_caller_outside_the_project_gets_not_found(client, project, normal_user):
    client.headers.update({"Authorization": f"Bearer {_token_for(normal_user)}"})
    response = client.get("/api/connectors/sync-schedules", params={"project_id": str(project.id)})
    assert response.status_code in (403, 404), response.text


def test_each_connection_lists_the_live_tables_its_syncs_wrote(
    admin_client, project, account, db_session
):
    synced = _connection(db_session, project, account, "Roster")
    other = _connection(db_session, project, account, "Archive")
    clients = _table(db_session, project, synced, "Roster - Clients")
    _table(db_session, project, synced, "Roster - Old", archived_at=datetime.now(timezone.utc))
    _table(db_session, project, synced, "Roster - Failed", status="error")

    body = _schedules(admin_client, project)

    by_id = {row["connector_id"]: row["tables"] for row in body["connections"]}
    assert by_id[str(other.id)] == []
    [table] = by_id[str(synced.id)]
    assert table["id"] == str(clients.id)
    assert (table["name"], table["row_count"]) == ("Roster - Clients", 12)
    assert set(table) == {"id", "name", "row_count", "updated_at"}


def test_a_table_the_caller_cannot_read_is_left_out(
    admin_client, project, account, db_session, monkeypatch
):
    from backend.api.connectors import sync_schedules

    synced = _connection(db_session, project, account, "Roster")
    shown = _table(db_session, project, synced, "Roster - Clients")
    hidden = _table(db_session, project, synced, "Roster - Payroll")
    real = sync_schedules.visible_ids
    monkeypatch.setattr(
        sync_schedules,
        "visible_ids",
        lambda session, project_id, kind, ids: real(session, project_id, kind, ids) - {hidden.id},
    )

    [row] = _schedules(admin_client, project)["connections"]

    assert [table["id"] for table in row["tables"]] == [str(shown.id)]
    assert "Roster - Payroll" not in str(row)
