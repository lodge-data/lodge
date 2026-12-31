"""Signing in again repairs a login in place, restarts what the refusal stopped,
and runs the pipelines that sync its connections."""

import uuid
from urllib.parse import parse_qs, urlparse

import pytest
from sqlmodel import select

from backend.api.connectors import oauth_identity
from backend.api.connectors.oauth_identity import current_identity as real_current_identity
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines import ManagedPipelineDefinition, ManagedPipelineRun
from backend.tests.support.pipeline_actors import pipeline_actor_scope  # noqa: F401

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

DRIVE_READ = "https://www.googleapis.com/auth/drive.readonly"
NEXT = "/projects/p/connections?connection_account=a"


@pytest.fixture(autouse=True)
def google_provider(monkeypatch):
    from backend.config import settings

    monkeypatch.setattr(settings, "google_drive_client_id", "test-google-client")
    monkeypatch.setattr(settings, "google_drive_client_secret", "test-google-secret")
    monkeypatch.setattr(
        "backend.api.connectors.oauth.exchange_code_for_credentials",
        lambda *_args, **_kwargs: {"refresh_token": "fresh-token", "scope": DRIVE_READ},
    )


@pytest.fixture
def revoked_login(db_session, project, admin_user, pipeline_actor_scope):  # noqa: F811
    """A shared Drive login Google revoked: two connections its refusal stopped,
    one a schema problem stopped, and a pipeline that syncs the first."""
    from backend.core.connectors.security.crypto import encrypt_credentials
    from backend.core.connectors.security.grants import bind_account
    from backend.modules.managed_pipelines.connector_pipelines import create_connection_pipeline

    account = ConnectorAccount(
        tenant_id=project.tenant_id,
        owner_user_id=admin_user.id,
        connector_type="google_drive",
        display_name="Google Drive",
        resource_config={},
        audience="projects",
        project_ids=[str(project.id)],
        allowed_actions=["read"],
        background_enabled=True,
        credentials_encrypted=encrypt_credentials({"refresh_token": "revoked-token"}),
        status="active",
    )
    db_session.add(account)
    db_session.flush()
    connectors = {}
    for name in ("Roster", "Schedule", "Budget"):
        connector = ConnectorConfig(
            project_id=project.id,
            tenant_id=project.tenant_id,
            connector_type="google_drive",
            display_name=name,
            config_json={"file_ids": [f"{name.lower()}-sheet"]},
            status="active",
        )
        bind_account(connector, account)
        db_session.add(connector)
        connectors[name] = connector
    db_session.flush()
    pipeline = create_connection_pipeline(
        db_session,
        project=project,
        connector=connectors["Roster"],
        name="Roster pipeline",
        actor_id=admin_user.id,
    )
    # Then Google refused the login, and each sync it stopped recorded why.
    account.status = "revoked"
    for name, kind in (
        ("Roster", "auth_revoked"),
        ("Schedule", "auth_revoked"),
        ("Budget", "schema_mismatch"),
    ):
        connectors[name].status = "error"
        connectors[name].last_error_kind = kind
        connectors[name].consecutive_failures = 3
    db_session.commit()
    return account, connectors, pipeline


def _sign_in_again(client, project, account):
    response = client.get(
        "/api/connectors/oauth/google_drive/authorize",
        params={"project_id": str(project.id), "account_id": str(account.id), "next": NEXT},
        follow_redirects=False,
    )
    assert response.status_code == 307, response.text
    return parse_qs(urlparse(response.headers["location"]).query)["state"][0]


def test_sign_in_again_updates_the_login_in_place_restarts_and_syncs_its_connections(
    admin_client, db_session, project, revoked_login
):
    account, connectors, pipeline = revoked_login
    original_credentials = account.credentials_encrypted
    state = _sign_in_again(admin_client, project, account)

    callback = admin_client.get(
        "/api/connectors/oauth/google_drive/callback",
        params={"code": "test-code", "state": state},
        follow_redirects=False,
    )

    assert callback.status_code == 302, callback.text
    target = urlparse(callback.headers["location"])
    assert target.path == "/projects/p/connections"
    query = parse_qs(target.query)
    assert query["connection_account"] == ["a"]
    assert query["signin"] == ["done"]
    db_session.expire_all()
    # Same login, fresh credentials, nothing about what it may do changed.
    assert db_session.exec(select(ConnectorAccount)).one().id == account.id
    refreshed = db_session.get(ConnectorAccount, account.id)
    assert refreshed.status == "active"
    assert refreshed.credentials_encrypted != original_credentials
    assert refreshed.allowed_actions == ["read"]
    assert refreshed.resource_config == {}
    # No new connection; each keeps what it syncs.
    rows = {row.display_name: row for row in db_session.exec(select(ConnectorConfig)).all()}
    assert set(rows) == {"Roster", "Schedule", "Budget"}
    assert {row.account_id for row in rows.values()} == {account.id}
    assert rows["Roster"].config_json == {"file_ids": ["roster-sheet"]}
    # What the refusal stopped is back in service; a schema problem is not a sign-in's to fix.
    for name in ("Roster", "Schedule"):
        assert (rows[name].status, rows[name].last_error_kind) == ("active", None)
        assert rows[name].consecutive_failures == 0
    assert (rows["Budget"].status, rows["Budget"].last_error_kind) == ("error", "schema_mismatch")
    # The pipeline that syncs Roster runs now; Schedule has none, so nothing is created for it.
    run_id, synced = query["runs"][0].split(":")
    assert synced == str(connectors["Roster"].id)
    run = db_session.get(ManagedPipelineRun, uuid.UUID(run_id))
    assert run is not None and run.definition_id == pipeline.id
    assert len(db_session.exec(select(ManagedPipelineDefinition)).all()) == 1


def test_sign_in_again_starts_pipelines_only_for_someone_who_may_run_them(
    db_session, project, admin_user, normal_user, revoked_login
):
    from backend.core.connectors.connection_test import resume_login_connections
    from backend.modules.managed_pipelines.connector_pipelines.login_resync import (
        resync_login_connections,
    )
    from backend.modules.permissions.members import add_member

    account, connectors, pipeline = revoked_login
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="editor")
    resume_login_connections(db_session, account.id)
    db_session.commit()

    editor = resync_login_connections(
        db_session, account_id=account.id, project=project, actor_id=normal_user.id
    )
    assert editor == {}
    assert db_session.exec(select(ManagedPipelineRun)).all() == []

    admin = resync_login_connections(
        db_session, account_id=account.id, project=project, actor_id=admin_user.id
    )
    [(run_id, synced)] = admin.items()
    assert synced == [connectors["Roster"].id]
    assert db_session.get(ManagedPipelineRun, run_id).definition_id == pipeline.id


def test_cancelled_sign_in_again_returns_to_the_page_and_changes_nothing(
    admin_client, db_session, project, revoked_login
):
    account, connectors, _pipeline = revoked_login
    original_credentials = account.credentials_encrypted
    state = _sign_in_again(admin_client, project, account)

    callback = admin_client.get(
        "/api/connectors/oauth/google_drive/callback",
        params={"state": state, "error": "access_denied"},
        follow_redirects=False,
    )

    assert callback.status_code == 302, callback.text
    target = urlparse(callback.headers["location"])
    assert target.path == "/projects/p/connections"
    assert parse_qs(target.query) == {
        "connection_account": ["a"],
        "signin": ["cancelled"],
    }
    db_session.expire_all()
    refreshed = db_session.get(ConnectorAccount, account.id)
    assert refreshed.status == "revoked"
    assert refreshed.credentials_encrypted == original_credentials
    for connector in connectors.values():
        assert db_session.get(ConnectorConfig, connector.id).status == "error"
    assert db_session.exec(select(ManagedPipelineRun)).all() == []


def test_a_slack_login_pasted_from_another_app_moves_to_the_lodge_app(
    admin_client, db_session, project, admin_user, monkeypatch
):
    """The old token names no login, so its workspace alone says it is the same one."""
    from backend.core.connectors.oauth import identity
    from backend.core.connectors.security.crypto import decrypt_credentials, encrypt_credentials
    from backend.core.connectors.security.grants import bind_account

    reads = {"workspace_id": "T1", "channel_ids": ["C1", "C2"]}
    account = ConnectorAccount(
        tenant_id=project.tenant_id,
        owner_user_id=admin_user.id,
        connector_type="slack",
        display_name="Slack",
        resource_config=reads,
        audience="projects",
        project_ids=[str(project.id)],
        allowed_actions=["read", "slack.Message.create"],
        background_enabled=True,
        credentials_encrypted=encrypt_credentials({"access_token": "xoxb-old"}),
        status="active",
    )
    db_session.add(account)
    db_session.flush()
    connector = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type="slack",
        display_name="Slack",
        config_json=reads,
        status="error",
        last_error_kind="permission_drift",
    )
    bind_account(connector, account)
    connector.status = "error"
    db_session.add(connector)
    db_session.commit()
    account_id, connector_id = account.id, connector.id
    saved = admin_client.put(
        "/api/connectors/oauth/slack/tenant-client",
        json={"project_id": str(project.id), "client_id": "1.2", "client_secret": "s"},
    )
    assert saved.status_code < 300, saved.text
    monkeypatch.setattr(
        "backend.api.connectors.oauth.exchange_code_for_credentials",
        lambda *_args, **_kwargs: {
            "access_token": "xoxb-new",
            "team": {"id": "T1", "name": "Acme"},
        },
    )
    workspace = identity._identity("T1", "Acme", fallback_login="T1")
    asked: list[str] = []
    monkeypatch.setitem(identity._WHOAMI, "slack", lambda token: asked.append(token) or workspace)
    monkeypatch.setattr(oauth_identity, "current_identity", real_current_identity)
    monkeypatch.setattr(oauth_identity, "identity_from_sign_in", identity.identity_from_sign_in)

    started = admin_client.get(
        "/api/connectors/oauth/slack/authorize",
        params={"project_id": str(project.id), "account_id": str(account_id), "next": NEXT},
        follow_redirects=False,
    )
    assert started.status_code == 307, started.text
    state = parse_qs(urlparse(started.headers["location"]).query)["state"][0]
    done = admin_client.get(
        "/api/connectors/oauth/slack/callback",
        params={"code": "test-code", "state": state},
        follow_redirects=False,
    )

    assert done.status_code == 302, done.text
    assert parse_qs(urlparse(done.headers["location"]).query)["signin"] == ["done"]
    assert "xoxb-old" in asked
    db_session.expire_all()
    moved = db_session.exec(select(ConnectorAccount)).one()
    assert moved.id == account_id
    assert decrypt_credentials(moved.credentials_encrypted)["access_token"] == "xoxb-new"
    assert moved.resource_config["channel_ids"] == ["C1", "C2"]
    assert moved.allowed_actions == ["read", "slack.Message.create"]
    kept = db_session.get(ConnectorConfig, connector_id)
    assert (kept.status, kept.last_error_kind) == ("active", None)
    assert kept.config_json["channel_ids"] == ["C1", "C2"]
