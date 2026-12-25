"""Anyone who can see a login sees where its items live; nobody else, and
only ids the login or this project's sources already store are looked up."""

import pytest

from backend.api.connectors import account_paths
from backend.core.connectors.security.crypto import encrypt_credentials
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.members import ProjectMember
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.conftest import _token_for

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _drive_login(db_session, project, owner, *, audience="projects", connector_type="google_drive"):
    row = ConnectorAccount(
        tenant_id=project.tenant_id,
        owner_user_id=owner.id,
        connector_type=connector_type,
        display_name="Roster",
        credentials_encrypted=encrypt_credentials({"access_token": "test-only"}),
        resource_config={
            "folder_ids": ["F1"],
            "ingest_overrides": {"sources": {"S1": {"spreadsheets": "tables"}}},
        },
        audience=audience,
        project_ids=[str(project.id)] if audience == "projects" else [],
        allowed_actions=["read"],
        status="active",
    )
    db_session.add(row)
    db_session.commit()
    db_session.refresh(row)
    return row


@pytest.fixture
def looked_up(monkeypatch):
    seen: dict = {}

    def fake(token, *, item_ids, drive_ids):
        seen.update(items=set(item_ids), drives=set(drive_ids))
        return {
            item: {"found": True, "name": item, "kind": "file", "path": ["My Drive"]}
            for item in item_ids
        }

    monkeypatch.setattr(account_paths, "drive_paths", fake)
    monkeypatch.setattr(account_paths, "account_credentials", lambda _s, _a: {"access_token": "t"})
    return seen


def test_owner_sees_paths_for_the_login_and_its_sources(
    admin_client, db_session, project, admin_user, looked_up
):
    login = _drive_login(db_session, project, admin_user)
    db_session.add(
        ConnectorConfig(
            tenant_id=project.tenant_id,
            project_id=project.id,
            account_id=login.id,
            connector_type="google_drive",
            display_name="Roster sync",
            credentials_encrypted="",
            config_json={"file_ids": ["S2"]},
        )
    )
    db_session.commit()
    response = admin_client.get(
        f"/api/connectors/accounts/{login.id}/paths", params={"project_id": str(project.id)}
    )
    assert response.status_code == 200, response.text
    assert looked_up["items"] == {"F1", "S1", "S2"}
    assert response.json()["paths"]["S1"]["path"] == ["My Drive"]


def test_someone_who_cannot_see_the_login_gets_nothing(
    client, db_session, project, admin_user, normal_user, looked_up
):
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="admin", tenant_id=None),
        )
    )
    db_session.commit()
    login = _drive_login(db_session, project, admin_user, audience="personal")
    client.headers.update({"Authorization": f"Bearer {_token_for(normal_user)}"})
    response = client.get(
        f"/api/connectors/accounts/{login.id}/paths", params={"project_id": str(project.id)}
    )
    assert response.status_code == 404
    assert looked_up == {}


def test_other_providers_get_names_for_saved_ids_only(
    admin_client, db_session, project, admin_user, looked_up, monkeypatch
):
    asked: dict = {}

    def fake_names(provider, credentials, ids, config):
        asked.update(provider=provider, ids=set(ids))
        return {gid: {"found": True, "name": f"Board {gid}"} for gid in ids}

    monkeypatch.setattr(account_paths, "item_names", fake_names)
    login = _drive_login(db_session, project, admin_user, connector_type="asana")
    login.resource_config = {"project_ids": ["11", "12"]}
    db_session.add(login)
    db_session.add(
        ConnectorConfig(
            tenant_id=project.tenant_id,
            project_id=project.id,
            account_id=login.id,
            connector_type="asana",
            display_name="Boards",
            credentials_encrypted="",
            config_json={"project_ids": ["12", "13"]},
        )
    )
    db_session.commit()
    response = admin_client.get(
        f"/api/connectors/accounts/{login.id}/paths", params={"project_id": str(project.id)}
    )
    assert response.status_code == 200, response.text
    assert asked == {"provider": "asana", "ids": {"11", "12", "13"}}
    assert response.json()["paths"]["13"]["name"] == "Board 13"
    assert looked_up == {}


def test_a_provider_with_nothing_to_name_looks_nothing_up(
    admin_client, db_session, project, admin_user, looked_up
):
    login = _drive_login(db_session, project, admin_user, connector_type="github")
    response = admin_client.get(
        f"/api/connectors/accounts/{login.id}/paths", params={"project_id": str(project.id)}
    )
    assert response.status_code == 200
    assert response.json() == {"paths": {}}
    assert looked_up == {}


def test_a_login_whose_credentials_cannot_be_read_says_to_reconnect(
    admin_client, db_session, project, admin_user, monkeypatch
):
    login = _drive_login(db_session, project, admin_user)
    login.credentials_encrypted = "not-a-fernet-token"
    db_session.add(login)
    db_session.commit()
    response = admin_client.get(
        f"/api/connectors/accounts/{login.id}/paths", params={"project_id": str(project.id)}
    )
    assert response.status_code == 502
    assert "reconnect" in response.json()["detail"]


def _drive_source(db_session, project, login, config, name="Roster sync"):
    row = ConnectorConfig(
        tenant_id=project.tenant_id,
        project_id=project.id,
        account_id=login.id,
        connector_type="google_drive",
        display_name=name,
        credentials_encrypted="",
        config_json=config,
    )
    db_session.add(row)
    db_session.commit()
    db_session.refresh(row)
    return row


OVERRIDE_ONLY = {
    "ingest": {
        kind: "off" for kind in ("documents", "spreadsheets", "images", "audio", "video", "other")
    },
    "ingest_overrides": {
        "sources": {"S3": {"spreadsheets": "tables"}, "S4": {"spreadsheets": "tables"}},
        "folders": {},
    },
}


def test_a_source_page_looks_up_only_that_source(
    admin_client, db_session, project, admin_user, looked_up
):
    login = _drive_login(db_session, project, admin_user)
    _drive_source(db_session, project, login, {"file_ids": ["S2"]}, name="Other")
    source = _drive_source(db_session, project, login, OVERRIDE_ONLY)

    response = admin_client.get(
        f"/api/connectors/accounts/{login.id}/paths",
        params={"project_id": str(project.id), "connector_id": str(source.id)},
    )

    assert response.status_code == 200, response.text
    assert looked_up["items"] == {"S3", "S4"}


def test_a_lookup_never_changes_the_source(
    admin_client, db_session, project, admin_user, looked_up
):
    """Anyone who can read the project can look names up, so the lookup only reads."""
    login = _drive_login(db_session, project, admin_user)
    source = _drive_source(db_session, project, login, OVERRIDE_ONLY)
    updated_at = source.updated_at

    response = admin_client.get(
        f"/api/connectors/accounts/{login.id}/paths",
        params={"project_id": str(project.id), "connector_id": str(source.id)},
    )

    assert response.status_code == 200, response.text
    db_session.expire_all()
    stored = db_session.get(ConnectorConfig, source.id)
    assert stored.config_json == OVERRIDE_ONLY
    assert stored.updated_at == updated_at


def test_a_source_on_another_login_is_not_found(
    admin_client, db_session, project, admin_user, looked_up
):
    login = _drive_login(db_session, project, admin_user)
    other = _drive_login(db_session, project, admin_user)
    source = _drive_source(db_session, project, other, OVERRIDE_ONLY)

    response = admin_client.get(
        f"/api/connectors/accounts/{login.id}/paths",
        params={"project_id": str(project.id), "connector_id": str(source.id)},
    )

    assert response.status_code == 404
    assert looked_up == {}


def test_a_source_says_which_files_its_syncs_read(admin_client, db_session, project, admin_user):
    login = _drive_login(db_session, project, admin_user)
    narrowed = _drive_source(db_session, project, login, OVERRIDE_ONLY)
    picked = _drive_source(db_session, project, login, {"file_ids": ["S2"]}, name="Picked")

    response = admin_client.get("/api/connectors", params={"project_id": str(project.id)})

    assert response.status_code == 200, response.text
    reads = {row["id"]: row["reads_only_file_ids"] for row in response.json()}
    assert reads[str(narrowed.id)] == ["S3", "S4"]
    assert reads[str(picked.id)] == []
