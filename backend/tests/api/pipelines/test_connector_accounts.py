"""Account boundaries exercised through real connector and OAuth endpoints."""

import uuid
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import HTTPException
from sqlmodel import select

from backend.api.connectors.update import _apply_owner_choice
from backend.core.connectors.security.crypto import encrypt_credentials
from backend.core.connectors.security.owner_changes import owner_reach
from backend.models.audit.logs import AuditLog
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.members import ProjectMember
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


def bind(client, project, account, **overrides):
    return client.post(
        "/api/connectors",
        json={
            "project_id": str(project.id),
            "connector_type": "github",
            "display_name": "Issues",
            "account_id": str(account.id),
            "config": {"repos": ["example/one"]},
            **overrides,
        },
    )


def test_binding_uses_canonical_account_and_rejects_wider_resources(
    admin_client, project, account, db_session
):
    response = bind(admin_client, project, account)
    assert response.status_code == 200, response.text
    assert response.json()["account_id"] == str(account.id)
    connector = db_session.get(ConnectorConfig, uuid.UUID(response.json()["id"]))
    assert connector.credentials_encrypted != account.credentials_encrypted
    denied = bind(admin_client, project, account, config={"repos": ["example/private"]})
    assert denied.status_code == 403, denied.text


def _sync(client, connector_id, **config):
    return client.patch(f"/api/connectors/{connector_id}", json={"config_json": config})


def test_the_owner_can_change_what_they_chose_at_setup(admin_client, project, account, db_session):
    connector_id = bind(admin_client, project, account).json()["id"]

    saved = _sync(
        admin_client, connector_id, repos=["example/one", "example/three"], include_closed=False
    )

    assert saved.status_code == 200, saved.text
    assert saved.json()["config_json"]["repos"] == ["example/one", "example/three"]
    db_session.refresh(account)
    assert account.resource_config == {
        "repos": ["example/one", "example/two", "example/three"],
        "include_closed": False,
    }
    [event] = db_session.exec(
        select(AuditLog).where(AuditLog.event_type == "connector.account.reach.update")
    ).all()
    assert event.details["previous_resource_config"] == {"repos": ["example/one", "example/two"]}


def test_a_change_that_would_stop_another_connection_is_refused(
    admin_client, project, account, db_session
):
    changing = bind(admin_client, project, account).json()["id"]
    other = bind(admin_client, project, account, display_name="Other")
    assert other.status_code == 200, other.text

    refused = _sync(admin_client, changing, repos=["example/one"], include_closed=False)
    added = _sync(admin_client, changing, repos=["example/three"])

    assert refused.status_code == 409, refused.text
    assert "separate login" in refused.json()["detail"]
    assert added.status_code == 200, added.text


def test_only_the_signed_in_owner_can_reach_further(
    admin_client, project, account, db_session, normal_user, admin_user
):
    connector_id = bind(admin_client, project, account).json()["id"]
    connector = db_session.get(ConnectorConfig, uuid.UUID(connector_id))

    owner = {"user_id": str(admin_user.id), "principal_kind": "user", "granted_scopes": None}
    for change in (
        {"user_id": str(normal_user.id)},
        {"granted_scopes": ["write:entities"]},
        {"principal_kind": "agent"},
    ):
        caller = SimpleNamespace(**{**owner, **change})
        _apply_owner_choice(db_session, connector, {"repos": ["example/three"]}, caller)
        assert account.resource_config["repos"] == ["example/one", "example/two"]


@pytest.mark.parametrize(
    ("connector_type", "saved", "changed"),
    [
        ("slack", {"workspace_id": "T1", "channel_ids": ["C1"]}, {"workspace_id": "T2"}),
        ("managed_postgres", {"endpoint": "a.example.com", "table": "x"}, {"endpoint": "b.test"}),
        ("erpnext", {"site_url": "https://a.example.com"}, {"site_url": "https://b.test"}),
        ("http_dataset", {"dataset_url": "https://a.example.com/x"}, {"auth_type": "bearer"}),
    ],
)
def test_a_saved_key_is_never_pointed_somewhere_else(connector_type, saved, changed):
    login = ConnectorAccount(connector_type=connector_type, resource_config=saved)

    with pytest.raises(HTTPException) as refused:
        owner_reach(login, {**saved, **changed})

    assert refused.value.status_code == 403


def test_settings_that_do_not_move_the_key_are_free():
    login = ConnectorAccount(
        connector_type="managed_postgres",
        resource_config={"endpoint": "a.example.com", "table": "x", "schema": "public"},
    )

    assert owner_reach(login, {"endpoint": "a.example.com", "table": "y"}) == {
        "endpoint": "a.example.com",
        "table": "y",
    }


def test_project_member_cannot_list_browse_or_use_personal_account(
    client, project, account, db_session, normal_user
):
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="admin", tenant_id=None),
        )
    )
    db_session.commit()
    client.headers.update({"Authorization": f"Bearer {_token_for(normal_user)}"})
    listing = client.get("/api/connectors/accounts", params={"project_id": str(project.id)})
    assert listing.status_code == 200, listing.text
    assert listing.json()["accounts"] == []
    assert bind(client, project, account).status_code == 403
    assert (
        client.get(
            f"/api/connectors/accounts/{account.id}/resources",
            params={"project_id": str(project.id)},
        ).status_code
        == 404
    )


def test_revoke_stops_reuse_and_removes_secret(admin_client, project, account, db_session):
    assert bind(admin_client, project, account).status_code == 200
    revoked = admin_client.delete(
        f"/api/connectors/accounts/{account.id}", params={"project_id": str(project.id)}
    )
    assert revoked.status_code == 200, revoked.text
    assert bind(admin_client, project, account).status_code == 403
    db_session.refresh(account)
    assert account.credentials_encrypted == ""


def test_owner_can_revoke_after_project_role_downgrade(
    client, project, account, db_session, normal_user
):
    account.owner_user_id = normal_user.id
    db_session.add(account)
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="viewer", tenant_id=None),
        )
    )
    db_session.commit()
    client.headers.update({"Authorization": f"Bearer {_token_for(normal_user)}"})

    revoked = client.delete(
        f"/api/connectors/accounts/{account.id}", params={"project_id": str(project.id)}
    )

    assert revoked.status_code == 200, revoked.text
    db_session.refresh(account)
    assert account.credentials_encrypted == ""


def test_cannot_expand_actions_or_resources_through_access_update(admin_client, project, account):
    body = {
        "project_id": str(project.id),
        "audience": "personal",
        "project_ids": [],
        "allowed_actions": ["read"],
        "resource_config": {"repos": ["example/private"]},
    }
    response = admin_client.put(f"/api/connectors/accounts/{account.id}/access", json=body)
    assert response.status_code == 403, response.text


def test_policy_disables_existing_personal_access(admin_client, project, account):
    policy = admin_client.put(
        "/api/connectors/accounts/policy",
        json={"project_id": str(project.id), "allow_personal": False},
    )
    assert policy.status_code == 200, policy.text
    assert bind(admin_client, project, account).status_code == 403


def test_popup_connects_before_resource_selection_and_only_creates_binding_on_save(
    admin_client, project, db_session, monkeypatch
):
    from sqlmodel import Session

    from backend.config import settings

    # Production closes each session and expires committed ORM objects.
    monkeypatch.setattr(
        "backend.api.connectors.oauth.get_session",
        lambda: Session(bind=db_session.connection(), join_transaction_mode="create_savepoint"),
    )
    monkeypatch.setattr(settings, "google_drive_client_id", "test-client")
    monkeypatch.setattr(settings, "google_drive_client_secret", "test-client-secret")
    monkeypatch.setattr(
        "backend.api.connectors.oauth.exchange_code_for_credentials",
        lambda *a, **k: {"refresh_token": "test-refresh", "access_token": "test-access"},
    )
    start = admin_client.post(
        "/api/connectors/oauth/gmail/start",
        json={
            "project_id": str(project.id),
            "next": "/",
            "access": {"allowed_actions": ["read", "gmail.send"]},
        },
    )
    assert start.status_code == 200, start.text
    account_id = start.json()["account_id"]
    params = parse_qs(urlsplit(start.json()["authorize_url"]).query)
    assert "https://www.googleapis.com/auth/gmail.send" in params["scope"][0]
    callback = admin_client.get(
        "/api/connectors/oauth/gmail/callback",
        params={"state": params["state"][0], "code": "test-code"},
    )
    assert callback.status_code == 200, callback.text
    assert "lodge.connector.connected" in callback.text
    assert "test-refresh" not in callback.text
    row = db_session.get(ConnectorAccount, uuid.UUID(account_id))
    assert row.status == "configuring"
    assert (
        db_session.exec(select(ConnectorConfig).where(ConnectorConfig.account_id == row.id)).first()
        is None
    )
    saved = admin_client.post(
        "/api/connectors",
        json={
            "project_id": str(project.id),
            "connector_type": "gmail",
            "display_name": "Work mail",
            "account_id": account_id,
            "config": {"label_ids": ["INBOX"]},
            "access": {"allowed_actions": ["read", "gmail.send"]},
        },
    )
    assert saved.status_code == 200, saved.text
    db_session.refresh(row)
    assert row.status == "active"
    assert row.resource_config == {"label_ids": ["INBOX"]}


def test_invalid_oauth_state_never_exchanges_code(admin_client, project, monkeypatch):
    from backend.config import settings

    monkeypatch.setattr(settings, "google_drive_client_id", "test-client")
    monkeypatch.setattr(settings, "google_drive_client_secret", "test-client-secret")
    monkeypatch.setattr(
        "backend.api.connectors.oauth.exchange_code_for_credentials",
        lambda *a, **k: pytest.fail("invalid state reached token exchange"),
    )
    start = admin_client.post(
        "/api/connectors/oauth/gmail/start", json={"project_id": str(project.id), "next": "/"}
    )
    assert start.status_code == 200, start.text
    callback = admin_client.get(
        "/api/connectors/oauth/gmail/callback", params={"state": "wrong", "code": "test-code"}
    )
    assert callback.status_code == 400


def test_configure_later_credentials_remain_private(admin_client, db_session, project, admin_user):
    from backend.core.agent.workflow_automation.connector_controls import create_workflow_connector
    from backend.core.auth.base import AuthUser

    actor = AuthUser(
        user_id=str(admin_user.id),
        email=admin_user.email,
        display_name=admin_user.display_name,
        is_admin=True,
    )
    connector = create_workflow_connector(
        db_session,
        project=project,
        connector_type="s3",
        display_name="Storage",
        config={},
        credentials={},
        reuse_credentials_from_connector_id=None,
        user=actor,
    )
    assert connector.account_id is not None
    account = db_session.get(ConnectorAccount, connector.account_id)
    assert account.owner_user_id == admin_user.id
    assert account.audience == "personal"
    assert account.status == "configuring"
    response = admin_client.post(
        f"/api/connectors/{connector.id}/credentials",
        json={"credentials": {"access_key_id": "test-key", "secret_access_key": "test-secret"}},
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "configuration_required"
    response = admin_client.patch(
        f"/api/connectors/{connector.id}",
        json={"config_json": {"bucket": "selected-bucket", "region": "us-east-1"}},
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "active"
    db_session.refresh(account)
    assert account.status == "active"
    assert account.resource_config == {"bucket": "selected-bucket", "region": "us-east-1"}
    assert account.audience == "personal"


def test_access_update_returns_complete_account_without_credentials(admin_client, project, account):
    response = admin_client.put(
        f"/api/connectors/accounts/{account.id}/access",
        json={
            "project_id": str(project.id),
            "audience": "personal",
            "project_ids": [],
            "allowed_actions": ["read"],
            "background_enabled": False,
            "resource_config": {"repos": ["example/one"]},
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["id"] == str(account.id)
    assert response.json()["resource_config"] == {"repos": ["example/one"]}
    assert response.json()["is_owner"] is True
    assert "credentials_encrypted" not in response.json()
    assert "test-only-token" not in response.text


def test_member_sees_who_to_ask_for_accounts_shared_elsewhere(
    client, project, account, db_session, admin_user, normal_user
):
    from backend.models.projects.projects import Project

    other = Project(tenant_id=project.tenant_id, name="Elsewhere", owner_id=admin_user.id)
    db_session.add(other)
    account.audience = "projects"
    account.project_ids = [str(other.id)]
    db_session.add(account)
    db_session.add(
        ConnectorAccount(
            tenant_id=project.tenant_id,
            owner_user_id=admin_user.id,
            connector_type="slack",
            display_name="Private workspace",
            credentials_encrypted=encrypt_credentials({"token": "test-only-token"}),
        )
    )
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="viewer", tenant_id=None),
        )
    )
    # A teammate's account that could never work here, because it may only be
    # written to, yields no hint: sharing it would not help.
    db_session.add(
        ConnectorAccount(
            tenant_id=project.tenant_id,
            owner_user_id=admin_user.id,
            connector_type="gmail",
            display_name="Outbox",
            audience="projects",
            project_ids=[str(other.id)],
            allowed_actions=["write"],
            credentials_encrypted=encrypt_credentials({"token": "test-only-token"}),
        )
    )
    db_session.commit()
    client.headers.update({"Authorization": f"Bearer {_token_for(normal_user)}"})

    def listing():
        response = client.get("/api/connectors/accounts", params={"project_id": str(project.id)})
        assert response.status_code == 200, response.text
        return response.json()

    # Only the kind and owner name leave the server; the personal Slack account stays hidden.
    before = listing()
    assert before["accounts"] == []
    assert before["share_hints"] == [
        {"connector_type": "github", "owner_name": admin_user.display_name}
    ]

    account.project_ids = [str(other.id), str(project.id)]
    db_session.add(account)
    db_session.commit()
    after = listing()
    assert [item["id"] for item in after["accounts"]] == [str(account.id)]
    assert after["share_hints"] == []


def test_account_list_names_whose_login_each_account_is(admin_client, project, account, admin_user):
    response = admin_client.get(f"/api/connectors/accounts?project_id={project.id}")
    assert response.status_code == 200, response.text
    [listed] = [item for item in response.json()["accounts"] if item["id"] == str(account.id)]
    assert listed["owner_name"] == admin_user.display_name
    assert listed["is_owner"] is True


def _pipeline_body(project, connector, name):
    from backend.models.pipelines import ManagedPipelineDefinitionCreate

    return ManagedPipelineDefinitionCreate.model_validate(
        {
            "project_id": str(project.id),
            "name": name,
            "nodes": [
                {
                    "node_key": "sync_issues",
                    "node_type": "connector_sync",
                    "display_name": "Sync issues",
                    "config": {"connector_id": str(connector.id), "dispatch_mode": "pipeline"},
                }
            ],
            "triggers": [
                {
                    "trigger_key": "manual",
                    "trigger_type": "manual",
                    "display_name": "Manual run",
                    "config": {},
                }
            ],
        }
    )


@pytest.mark.usefixtures("pipeline_actor_scope")
def test_a_pipeline_cannot_be_saved_using_a_connection_its_owner_cannot_use(
    project, account, db_session, admin_user, normal_user
):
    from backend.models.pipelines import ManagedPipelineDefinitionUpdate
    from backend.modules.managed_pipelines import (
        create_pipeline_definition,
        update_pipeline_definition,
    )
    from backend.modules.managed_pipelines.errors import ManagedPipelinePermissionError

    connector = ConnectorConfig(
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="github",
        display_name="Issues",
        account_id=account.id,
        config_json={"repos": ["example/one"]},
        credentials_encrypted=encrypt_credentials({"__lodge_account_id": str(account.id)}),
    )
    db_session.add(connector)
    normal_user.tenant_id = project.tenant_id
    db_session.add(normal_user)
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="editor", tenant_id=None),
        )
    )
    db_session.flush()

    # The account is personal to its owner, so only a pipeline they own may sync it.
    with pytest.raises(ManagedPipelinePermissionError, match="owner cannot use a connection"):
        create_pipeline_definition(
            db_session,
            project=project,
            body=_pipeline_body(project, connector, "Teammate issues"),
            actor_id=normal_user.id,
        )

    owned = create_pipeline_definition(
        db_session,
        project=project,
        body=_pipeline_body(project, connector, "Owner issues"),
        actor_id=admin_user.id,
    )
    assert owned.owner_id == admin_user.id

    # A teammate's edit would make them the owner, and they cannot use it.
    with pytest.raises(ManagedPipelinePermissionError, match="owner cannot use a connection"):
        update_pipeline_definition(
            db_session,
            project=project,
            definition_id=owned.id,
            body=ManagedPipelineDefinitionUpdate(
                nodes=_pipeline_body(project, connector, "Owner issues").nodes
            ),
            actor_id=normal_user.id,
        )


@pytest.mark.usefixtures("pipeline_actor_scope")
def test_only_its_owner_can_change_a_pipeline_that_syncs_their_personal_login(
    project, account, db_session, admin_user, normal_user
):
    # A personal login runs its owner's own pipelines unattended, so nobody else,
    # administrators included, may build, schedule or resume one in their name.
    from backend.modules.managed_pipelines import create_pipeline_definition
    from backend.modules.managed_pipelines.definitions.service import (
        set_pipeline_triggers_enabled,
    )
    from backend.modules.managed_pipelines.errors import ManagedPipelinePermissionError

    connector = ConnectorConfig(
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="github",
        display_name="Issues",
        account_id=account.id,
        config_json={"repos": ["example/one"]},
        credentials_encrypted=encrypt_credentials({"__lodge_account_id": str(account.id)}),
    )
    db_session.add(connector)
    normal_user.tenant_id = project.tenant_id
    db_session.add(normal_user)
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="editor", tenant_id=None),
        )
    )
    admin_user.tenant_id = project.tenant_id
    db_session.add(admin_user)
    db_session.flush()
    named_owner = _pipeline_body(project, connector, "Lent issues")
    named_owner.owner_id = admin_user.id

    with pytest.raises(ManagedPipelinePermissionError, match="personal login"):
        create_pipeline_definition(
            db_session,
            project=project,
            body=named_owner,
            actor_id=normal_user.id,
            actor_is_administrator=True,
        )

    owned = create_pipeline_definition(
        db_session,
        project=project,
        body=_pipeline_body(project, connector, "Owner issues"),
        actor_id=admin_user.id,
    )
    with pytest.raises(ManagedPipelinePermissionError, match="personal login"):
        set_pipeline_triggers_enabled(
            db_session,
            project=project,
            definition_id=owned.id,
            actor_id=normal_user.id,
            enabled=True,
        )
    resumed = set_pipeline_triggers_enabled(
        db_session, project=project, definition_id=owned.id, actor_id=admin_user.id, enabled=True
    )
    assert resumed.triggers_enabled is True


@pytest.mark.usefixtures("pipeline_actor_scope")
def test_switching_to_a_login_without_background_use_flags_unattended_pipelines(
    project, account, db_session, admin_user, normal_user
):
    from backend.api.connectors.switch_account import lost_capabilities
    from backend.modules.managed_pipelines import create_pipeline_definition

    connector = ConnectorConfig(
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="github",
        display_name="Issues",
        config_json={"repos": ["example/one"]},
        credentials_encrypted=encrypt_credentials({"personal_access_token": "test-only"}),
    )
    db_session.add(connector)
    db_session.flush()
    foreground = ConnectorAccount(
        tenant_id=project.tenant_id,
        owner_user_id=admin_user.id,
        connector_type="github",
        display_name="No background",
        credentials_encrypted=encrypt_credentials({"personal_access_token": "test-only"}),
        audience="projects",
        project_ids=[str(project.id)],
        background_enabled=False,
    )
    own_personal = ConnectorAccount(
        tenant_id=project.tenant_id,
        owner_user_id=admin_user.id,
        connector_type="github",
        display_name="Mine",
        credentials_encrypted=encrypt_credentials({"personal_access_token": "test-only"}),
    )
    someone_elses_personal = ConnectorAccount(
        tenant_id=project.tenant_id,
        owner_user_id=normal_user.id,
        connector_type="github",
        display_name="Theirs",
        credentials_encrypted=encrypt_credentials({"personal_access_token": "test-only"}),
    )
    # No pipeline runs it unattended yet: nothing is lost, even without a prior login.
    assert lost_capabilities(db_session, connector, None, foreground) == []

    body = _pipeline_body(project, connector, "Hourly issues")
    body.triggers.append(
        body.triggers[0].model_copy(
            update={
                "trigger_key": "hourly",
                "trigger_type": "interval",
                "config": {"interval_minutes": 60},
            }
        )
    )
    create_pipeline_definition(db_session, project=project, body=body, actor_id=admin_user.id)

    assert lost_capabilities(db_session, connector, None, foreground) == ["background"]
    # The pipeline is the login owner's own, so their personal login keeps it running.
    assert lost_capabilities(db_session, connector, None, own_personal) == []
    assert lost_capabilities(db_session, connector, None, someone_elses_personal) == ["background"]


def test_an_unused_login_can_be_deleted(admin_client, project, account, db_session):
    removed = admin_client.post(
        f"/api/connectors/accounts/{account.id}/remove", params={"project_id": str(project.id)}
    )
    assert removed.status_code == 200, removed.text
    db_session.expire_all()
    assert db_session.get(ConnectorAccount, account.id) is None
    listing = admin_client.get("/api/connectors/accounts", params={"project_id": str(project.id)})
    assert all(item["id"] != str(account.id) for item in listing.json()["accounts"])


def test_a_login_in_use_is_not_deleted_and_names_its_connections(
    admin_client, project, account, db_session
):
    assert bind(admin_client, project, account).status_code == 200
    refused = admin_client.post(
        f"/api/connectors/accounts/{account.id}/remove", params={"project_id": str(project.id)}
    )
    assert refused.status_code == 409, refused.text
    detail = refused.json()["detail"]
    # Structured, so a client can show which connections and where they live.
    assert detail["reason"] == "in_use"
    assert "Issues" in detail["message"]
    assert [(row["name"], row["project_name"]) for row in detail["connections"]] == [
        ("Issues", project.name)
    ]
    db_session.expire_all()
    kept = db_session.get(ConnectorAccount, account.id)
    # Refusing changes nothing: the login is neither deleted nor revoked.
    assert kept is not None and kept.status == "active" and kept.credentials_encrypted


def _hide_from_caller(monkeypatch, connector_ids):
    """Simulate row-level security hiding these connections from the request:
    they are neither listed nor counted."""
    from backend.api.connectors import accounts as accounts_api
    from backend.api.connectors.account_uses import LoginUses

    real = accounts_api.login_uses

    def visible_only(session, account_id, user):
        uses = real(session, account_id, user)
        return LoginUses(
            connections=[row for row in uses.connections if row.id not in connector_ids],
            views=[view for view in uses.views if uuid.UUID(view["id"]) not in connector_ids],
            hidden=None,
        )

    monkeypatch.setattr(accounts_api, "login_uses", visible_only)


def test_a_login_used_by_a_connection_the_caller_cannot_see_is_kept(
    admin_client, project, account, db_session, monkeypatch
):
    bound = bind(admin_client, project, account)
    assert bound.status_code == 200
    _hide_from_caller(monkeypatch, {uuid.UUID(bound.json()["id"])})
    refused = admin_client.post(
        f"/api/connectors/accounts/{account.id}/remove", params={"project_id": str(project.id)}
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["reason"] == "hidden_use"
    assert "project you can't open" in refused.json()["detail"]["message"]
    db_session.expire_all()
    kept = db_session.get(ConnectorAccount, account.id)
    assert kept is not None and kept.status == "active"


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


def _other_project(db_session, project, owner, name):
    from backend.models.projects.projects import Project

    other = Project(tenant_id=project.tenant_id, name=name, owner_id=owner.id)
    db_session.add(other)
    db_session.commit()
    db_session.refresh(other)
    return other


def _uses(client, project, account):
    response = client.get(
        f"/api/connectors/accounts/{account.id}/uses", params={"project_id": str(project.id)}
    )
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.usefixtures("pipeline_actor_scope")
def test_uses_lists_each_connection_with_its_project_and_pipelines(
    admin_client, project, account, db_session, admin_user
):
    from backend.modules.managed_pipelines import create_pipeline_definition

    here = _connection(db_session, project, account, "Issues")
    other = _other_project(db_session, project, admin_user, "Athletics")
    there = _connection(db_session, other, account, "Athletics issues")
    create_pipeline_definition(
        db_session,
        project=project,
        body=_pipeline_body(project, here, "Nightly issues"),
        actor_id=admin_user.id,
    )
    db_session.commit()

    uses = _uses(admin_client, project, account)

    assert uses["hidden"] is None
    by_id = {row["id"]: row for row in uses["connections"]}
    assert set(by_id) == {str(here.id), str(there.id)}
    assert by_id[str(here.id)]["project_name"] == project.name
    assert [item["name"] for item in by_id[str(here.id)]["pipelines"]] == ["Nightly issues"]
    assert by_id[str(there.id)] == {
        "id": str(there.id),
        "name": "Athletics issues",
        "project_id": str(other.id),
        "project_name": "Athletics",
        "pipelines": [],
        "can_remove": True,
    }


def test_uses_counts_connections_in_projects_the_caller_cannot_open(
    client, project, db_session, admin_user, normal_user
):
    # A login of normal_user's, used here and in a project they are not a member of.
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="admin", tenant_id=None),
        )
    )
    login = ConnectorAccount(
        tenant_id=project.tenant_id,
        owner_user_id=normal_user.id,
        connector_type="github",
        display_name="Mine",
        audience="tenant",
        credentials_encrypted=encrypt_credentials({"personal_access_token": "test-only"}),
        resource_config={"repos": ["example/one"]},
    )
    db_session.add(login)
    db_session.commit()
    _connection(db_session, project, login, "Issues")
    secret = _other_project(db_session, project, admin_user, "Secret")
    hidden = _connection(db_session, secret, login, "Secret issues")
    client.headers.update({"Authorization": f"Bearer {_token_for(normal_user)}"})

    uses = _uses(client, project, login)
    assert [row["name"] for row in uses["connections"]] == ["Issues"]
    # The request role cannot count connections hidden by project RLS.
    assert uses["hidden"] is None
    # When both rows are readable by the session, project permissions still
    # withhold the name and expose only the count.
    from backend.api.connectors.account_uses import login_uses
    from backend.core.auth.base import AuthUser

    caller = AuthUser(
        user_id=str(normal_user.id), email=normal_user.email, display_name=normal_user.display_name
    )
    scoped = login_uses(db_session, login.id, caller)
    assert scoped.hidden == 1
    assert [row["name"] for row in scoped.views] == ["Issues"]
    assert "Secret" not in str(uses)

    refused = client.post(
        f"/api/connectors/accounts/{login.id}/remove",
        params={"project_id": str(project.id), "with_connections": "true"},
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["reason"] == "hidden_use"
    db_session.expire_all()
    assert db_session.get(ConnectorAccount, login.id) is not None
    assert db_session.get(ConnectorConfig, hidden.id) is not None
    assert (
        len(
            db_session.exec(
                select(ConnectorConfig).where(ConnectorConfig.account_id == login.id)
            ).all()
        )
        == 2
    )


def test_a_revoked_login_is_deleted_with_the_connections_it_left_behind(
    admin_client, project, account, db_session
):
    connection = _connection(db_session, project, account, "Issues")
    revoked = admin_client.delete(
        f"/api/connectors/accounts/{account.id}", params={"project_id": str(project.id)}
    )
    assert revoked.status_code == 200, revoked.text

    # A revoked login still lists its connections, so they can be removed with it.
    uses = _uses(admin_client, project, account)
    assert [(row["id"], row["can_remove"]) for row in uses["connections"]] == [
        (str(connection.id), True)
    ]
    assert uses["hidden"] is None
    removed = admin_client.post(
        f"/api/connectors/accounts/{account.id}/remove",
        params={"project_id": str(project.id), "with_connections": "true"},
    )

    assert removed.status_code == 200, removed.text
    db_session.expire_all()
    assert db_session.get(ConnectorAccount, account.id) is None
    assert db_session.get(ConnectorConfig, connection.id) is None


def test_a_login_and_its_connections_are_deleted_together(
    admin_client, project, account, db_session, admin_user
):
    from backend.models.audit.logs import AuditLog

    first = _connection(db_session, project, account, "Issues")
    second = _connection(
        db_session, _other_project(db_session, project, admin_user, "Other"), account, "More"
    )

    removed = admin_client.post(
        f"/api/connectors/accounts/{account.id}/remove",
        params={"project_id": str(project.id), "with_connections": "true"},
    )

    assert removed.status_code == 200, removed.text
    db_session.expire_all()
    assert db_session.get(ConnectorAccount, account.id) is None
    assert db_session.get(ConnectorConfig, first.id) is None
    assert db_session.get(ConnectorConfig, second.id) is None
    [event] = db_session.exec(
        select(AuditLog).where(
            AuditLog.event_type == "connector.account.remove",
            AuditLog.target_id == str(account.id),
        )
    ).all()
    assert sorted(event.details["removed_connections"]) == sorted([str(first.id), str(second.id)])


def test_a_connection_the_caller_cannot_remove_blocks_the_whole_delete(
    admin_client, project, db_session, normal_user
):
    # A teammate's login shared with the organization: an administrator may
    # manage it, but only its owner may remove its connections.
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="editor", tenant_id=None),
        )
    )
    login = ConnectorAccount(
        tenant_id=project.tenant_id,
        owner_user_id=normal_user.id,
        connector_type="github",
        display_name="Teammate",
        audience="tenant",
        credentials_encrypted=encrypt_credentials({"personal_access_token": "test-only"}),
        resource_config={"repos": ["example/one"]},
    )
    db_session.add(login)
    db_session.commit()
    connection = _connection(db_session, project, login, "Issues")

    assert [row["can_remove"] for row in _uses(admin_client, project, login)["connections"]] == [
        False
    ]
    refused = admin_client.post(
        f"/api/connectors/accounts/{login.id}/remove",
        params={"project_id": str(project.id), "with_connections": "true"},
    )

    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"]["reason"] == "not_removable"
    assert [row["name"] for row in refused.json()["detail"]["connections"]] == ["Issues"]
    db_session.expire_all()
    assert db_session.get(ConnectorAccount, login.id) is not None
    assert db_session.get(ConnectorConfig, connection.id) is not None


def test_a_hidden_connection_rolls_back_the_connections_already_removed(
    admin_client, project, account, db_session, monkeypatch
):
    visible = _connection(db_session, project, account, "Issues")
    hidden = _connection(db_session, project, account, "Hidden issues")
    _hide_from_caller(monkeypatch, {hidden.id})

    refused = admin_client.post(
        f"/api/connectors/accounts/{account.id}/remove",
        params={"project_id": str(project.id), "with_connections": "true"},
    )

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["reason"] == "hidden_use"
    db_session.expire_all()
    assert db_session.get(ConnectorAccount, account.id) is not None
    # The foreign key refused after the visible connection was removed, and
    # nothing committed.
    assert db_session.get(ConnectorConfig, visible.id) is not None
    assert db_session.get(ConnectorConfig, hidden.id) is not None


def test_a_login_is_not_deleted_with_its_connections_on_a_branch(
    admin_client, project, account, db_session, monkeypatch
):
    from backend.api.connectors import accounts as accounts_api

    connection = _connection(db_session, project, account, "Issues")
    # Removing a connection on a branch only records a branch change.
    monkeypatch.setattr(accounts_api, "current_project_branch_id", lambda: uuid.uuid4())

    refused = admin_client.post(
        f"/api/connectors/accounts/{account.id}/remove",
        params={"project_id": str(project.id), "with_connections": "true"},
    )

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["reason"] == "branch_selected"
    db_session.expire_all()
    assert db_session.get(ConnectorAccount, account.id) is not None
    assert db_session.get(ConnectorConfig, connection.id) is not None


def test_account_list_names_connections_in_other_projects(
    admin_client, project, account, db_session, admin_user
):
    other = _other_project(db_session, project, admin_user, "Athletics")
    _connection(db_session, other, account, "Athletics issues")
    _connection(db_session, project, account, "Issues here")

    response = admin_client.get("/api/connectors/accounts", params={"project_id": str(project.id)})

    assert response.status_code == 200, response.text
    [listed] = [item for item in response.json()["accounts"] if item["id"] == str(account.id)]
    assert listed["used_elsewhere"] == [{"name": "Athletics issues", "project_name": "Athletics"}]


def test_someone_else_cannot_delete_a_login(client, project, account, db_session, normal_user):
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="admin", tenant_id=None),
        )
    )
    db_session.commit()
    client.headers.update({"Authorization": f"Bearer {_token_for(normal_user)}"})
    refused = client.post(
        f"/api/connectors/accounts/{account.id}/remove", params={"project_id": str(project.id)}
    )
    assert refused.status_code == 404
    db_session.expire_all()
    assert db_session.get(ConnectorAccount, account.id) is not None


@pytest.mark.parametrize("why", ["revoked", "expired", "no_actions"])
def test_a_connection_whose_login_stopped_working_stays_listed(
    admin_client, project, account, db_session, why
):
    bound = bind(admin_client, project, account)
    assert bound.status_code == 200, bound.text
    connector_id = bound.json()["id"]
    if why == "revoked":
        revoked = admin_client.delete(
            f"/api/connectors/accounts/{account.id}", params={"project_id": str(project.id)}
        )
        assert revoked.status_code == 200, revoked.text
    elif why == "expired":
        db_session.refresh(account)
        account.status = "expired"
        db_session.add(account)
        db_session.commit()
    else:
        db_session.refresh(account)
        account.background_enabled = False
        account.allowed_actions = []
        db_session.add(account)
        db_session.commit()

    # The page that lists connections is where someone goes to fix or remove it.
    listing = admin_client.get("/api/connectors", params={"project_id": str(project.id)})
    assert listing.status_code == 200, listing.text
    assert connector_id in {item["id"] for item in listing.json()}
    detail = admin_client.get(f"/api/connectors/{connector_id}")
    assert detail.status_code == 200, detail.text


def test_a_connection_on_a_revoked_login_cannot_get_a_new_pipeline(admin_client, project, account):
    bound = bind(admin_client, project, account)
    assert bound.status_code == 200, bound.text
    assert (
        admin_client.delete(
            f"/api/connectors/accounts/{account.id}", params={"project_id": str(project.id)}
        ).status_code
        == 200
    )
    created = admin_client.post(
        f"/api/connectors/{bound.json()['id']}/pipelines", json={"name": "Retry issues"}
    )
    # Listed so it can be fixed, but nothing new may run on a login that no longer works.
    assert created.status_code in (400, 403, 409), created.text


def test_a_personal_login_still_hides_its_connections_from_others(
    client, project, account, db_session, normal_user, admin_client
):
    bound = bind(admin_client, project, account)
    assert bound.status_code == 200, bound.text
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="admin", tenant_id=None),
        )
    )
    db_session.commit()
    client.headers.update({"Authorization": f"Bearer {_token_for(normal_user)}"})
    listing = client.get("/api/connectors", params={"project_id": str(project.id)})
    assert listing.status_code == 200, listing.text
    assert bound.json()["id"] not in {item["id"] for item in listing.json()}


def _google_login(db_session, project, admin_user, kind, scopes):
    row = ConnectorAccount(
        tenant_id=project.tenant_id,
        owner_user_id=admin_user.id,
        connector_type=kind,
        display_name=kind,
        credentials_encrypted=encrypt_credentials(
            {"access_token": "test-only", "granted_scopes": scopes}
        ),
        resource_config={},
    )
    db_session.add(row)
    db_session.commit()
    db_session.refresh(row)
    return row


def _allow(client, project, login, actions):
    return client.put(
        f"/api/connectors/accounts/{login.id}/access",
        json={
            "project_id": str(project.id),
            "audience": "personal",
            "project_ids": [],
            "allowed_actions": ["read", *actions],
            "background_enabled": False,
            "resource_config": {},
        },
    )


def test_an_action_the_stored_google_grant_covers_is_allowed_without_signing_in(
    admin_client, project, admin_user, db_session
):
    # Calendar logins already hold calendar.events: allowing event edits needs no sign-in.
    calendar = _google_login(
        db_session,
        project,
        admin_user,
        "google_calendar",
        [
            "https://www.googleapis.com/auth/calendar.events",
            "https://www.googleapis.com/auth/calendar.calendarlist.readonly",
        ],
    )
    allowed = _allow(admin_client, project, calendar, ["google_calendar.Event.update"])
    assert allowed.status_code == 200, allowed.text
    assert "google_calendar.Event.update" in allowed.json()["allowed_actions"]


def test_an_action_the_stored_grant_lacks_still_needs_a_sign_in(
    admin_client, project, admin_user, db_session
):
    drive = _google_login(
        db_session,
        project,
        admin_user,
        "google_drive",
        ["https://www.googleapis.com/auth/drive.readonly"],
    )
    refused = _allow(admin_client, project, drive, ["google_drive.Row.update"])
    assert refused.status_code == 409, refused.text
    db_session.expire_all()
    assert db_session.get(ConnectorAccount, drive.id).allowed_actions == ["read"]
