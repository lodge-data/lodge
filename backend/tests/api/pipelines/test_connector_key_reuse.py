"""Who may create a connector that reuses another connector's saved key.

`reuse_credentials_from_connector_id` copies a key server side, so every
refusal here must keep the key out of the response."""

from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.agent.workflow_automation.connector_controls import (
    create_workflow_connector,
)
from backend.core.auth.base import AuthUser
from backend.core.authz.capabilities import KNOWN_CAPABILITIES, Capability
from backend.core.connectors.security.crypto import encrypt_credentials
from backend.models.access.users import User
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.permissions import role_definitions as roles
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.conftest import _token_for
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

SAVED_TOKEN = "saved-token-must-not-appear-in-responses"


def _courtlistener_body(project_id: uuid.UUID, **overrides: object) -> dict:
    return {
        "project_id": str(project_id),
        "connector_type": "courtlistener_recap",
        "display_name": "RECAP dockets",
        "config": {"resource": "dockets", "docket_id": 69510553},
        "credentials": {},
        **overrides,
    }


def _saved_key_connector(client: TestClient, project_id: uuid.UUID, **access: object) -> str:
    body = _courtlistener_body(
        project_id,
        display_name="CourtListener key",
        credentials={"api_token": SAVED_TOKEN},
    )
    if access:
        body["access"] = access
    response = client.post("/api/connectors", json=body)
    assert response.status_code == 200, response.text
    return response.json()["id"]


def _join_project(session: Session, project: Project, user: User, role_id: uuid.UUID) -> None:
    session.add(ProjectMember(project_id=project.id, user_id=user.id, role_id=role_id))
    session.commit()


def _shared_key_connector(client: TestClient, project: Project) -> str:
    return _saved_key_connector(
        client, project.id, audience="projects", project_ids=[str(project.id)]
    )


def test_a_key_from_another_project_is_not_found(
    admin_client: TestClient, project: Project, db_session: Session, admin_user: User
) -> None:
    other = Project(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        name="Other project",
        owner_id=admin_user.id,
    )
    db_session.add(other)
    db_session.commit()
    source_id = _saved_key_connector(admin_client, other.id)

    response = admin_client.post(
        "/api/connectors",
        json=_courtlistener_body(project.id, reuse_credentials_from_connector_id=source_id),
    )

    assert response.status_code == 404, response.text
    assert response.json()["detail"] == "Credential source connector not found"
    assert SAVED_TOKEN not in response.text


def test_a_key_from_another_connector_type_is_refused(
    admin_client: TestClient, project: Project
) -> None:
    source_id = _saved_key_connector(admin_client, project.id)

    response = admin_client.post(
        "/api/connectors",
        json={
            "project_id": str(project.id),
            "connector_type": "openalex",
            "display_name": "OpenAlex",
            "config": {"query": "governance", "max_works": 5},
            "credentials": {},
            "reuse_credentials_from_connector_id": source_id,
        },
    )

    assert response.status_code == 400, response.text
    assert "type must match" in response.json()["detail"]
    assert SAVED_TOKEN not in response.text


def test_someone_else_cannot_reuse_a_personal_key(
    admin_client: TestClient,
    client: TestClient,
    project: Project,
    db_session: Session,
    normal_user: User,
) -> None:
    source_id = _saved_key_connector(admin_client, project.id)
    _join_project(
        db_session, project, normal_user, role_id_for_key(db_session, key="admin", tenant_id=None)
    )
    client.headers.update({"Authorization": f"Bearer {_token_for(normal_user)}"})

    response = client.post(
        "/api/connectors",
        json=_courtlistener_body(project.id, reuse_credentials_from_connector_id=source_id),
    )

    assert response.status_code == 403, response.text
    assert SAVED_TOKEN not in response.text


def test_a_shared_key_can_be_reused_by_a_project_member(
    admin_client: TestClient,
    client: TestClient,
    project: Project,
    db_session: Session,
    normal_user: User,
) -> None:
    source_id = _shared_key_connector(admin_client, project)
    _join_project(
        db_session, project, normal_user, role_id_for_key(db_session, key="admin", tenant_id=None)
    )
    client.headers.update({"Authorization": f"Bearer {_token_for(normal_user)}"})

    response = client.post(
        "/api/connectors",
        json=_courtlistener_body(project.id, reuse_credentials_from_connector_id=source_id),
    )

    assert response.status_code == 200, response.text
    assert SAVED_TOKEN not in response.text


def _project_held_key(session: Session, project: Project) -> ConnectorConfig:
    """A connection that holds its own key, with no shared login whose grant
    would refuse the caller first: only the connector.read check guards it."""
    source = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type="courtlistener_recap",
        display_name="Project-held CourtListener key",
        credentials_encrypted=encrypt_credentials({"api_token": SAVED_TOKEN}),
        config_json={"resource": "dockets", "docket_id": 69510553},
        status="active",
    )
    session.add(source)
    session.commit()
    return source


def _member_without_connector_read(
    session: Session, project: Project, user: User, capability: str
) -> None:
    role = roles.create_role(
        session,
        tenant_id=DEFAULT_TEST_TENANT_ID,
        actor_capabilities=KNOWN_CAPABILITIES,
        key="writer_without_connector_read",
        name="Writer without connector read",
        capabilities=[Capability.PROJECT_READ, capability],
    )
    session.commit()
    _join_project(session, project, user, role.id)


def test_a_writer_who_cannot_read_connectors_cannot_borrow_a_key(
    client: TestClient,
    project: Project,
    db_session: Session,
    normal_user: User,
) -> None:
    source = _project_held_key(db_session, project)
    _member_without_connector_read(db_session, project, normal_user, Capability.ASSET_WRITE_CONTENT)
    client.headers.update({"Authorization": f"Bearer {_token_for(normal_user)}"})

    response = client.post(
        "/api/connectors",
        json=_courtlistener_body(project.id, reuse_credentials_from_connector_id=str(source.id)),
    )

    assert response.status_code == 404, response.text
    assert response.json()["detail"] == "Credential source connector not found"
    assert SAVED_TOKEN not in response.text


def test_the_automation_agent_cannot_borrow_a_key_its_user_cannot_read(
    project: Project, db_session: Session, normal_user: User
) -> None:
    source = _project_held_key(db_session, project)
    _member_without_connector_read(
        db_session, project, normal_user, Capability.PIPELINE_AUTOMATION_MANAGE
    )
    actor = AuthUser(
        user_id=str(normal_user.id),
        email=normal_user.email,
        display_name=normal_user.display_name,
        is_admin=False,
    )

    with pytest.raises(HTTPException) as refused:
        create_workflow_connector(
            db_session,
            project=project,
            connector_type="courtlistener_recap",
            display_name="Borrowed key",
            config={"resource": "dockets", "docket_id": 69510553},
            credentials={},
            reuse_credentials_from_connector_id=source.id,
            user=actor,
        )

    assert refused.value.status_code == 404
    assert refused.value.detail == "Credential source connector not found"
    assert SAVED_TOKEN not in str(refused.value.detail)


DATASET_KEY = "dataset-key-must-not-appear-in-responses"


@pytest.fixture
def public_dataset_hosts(monkeypatch: pytest.MonkeyPatch) -> None:
    """Treat every dataset host as public so no test resolves DNS."""
    from backend.core.connectors.sources.http_dataset import source as http_dataset_source

    monkeypatch.setattr(
        http_dataset_source, "public_fetch_target_allowed", lambda *_a, **_k: (True, "ok")
    )


def _dataset_config(url: str) -> dict:
    return {
        "dataset_url": url,
        "data_format": "json",
        "output_table_name": "games",
        "primary_key": ["id"],
        "auth_type": "api_key_header",
        "auth_header_name": "X-Api-Key",
    }


def _dataset_body(project_id: uuid.UUID, url: str, **overrides: object) -> dict:
    return {
        "project_id": str(project_id),
        "connector_type": "http_dataset",
        "display_name": "Games feed",
        "config": _dataset_config(url),
        "credentials": {},
        **overrides,
    }


def _stored_dataset_key(session: Session, project: Project) -> ConnectorConfig:
    source = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type="http_dataset",
        display_name="Project-held dataset key",
        credentials_encrypted=encrypt_credentials({"api_key": DATASET_KEY}),
        config_json=_dataset_config("https://rest.courtmetrics.com/v1/games"),
        status="active",
    )
    session.add(source)
    session.commit()
    return source


def _shared_dataset_key(client: TestClient, project: Project) -> str:
    response = client.post(
        "/api/connectors",
        json=_dataset_body(
            project.id,
            "https://rest.courtmetrics.com/v1/games",
            credentials={"api_key": DATASET_KEY},
            access={"audience": "projects", "project_ids": [str(project.id)]},
        ),
    )
    assert response.status_code == 200, response.text
    return response.json()["id"]


def _dataset_source_id(held: str, client: TestClient, session: Session, project: Project) -> str:
    if held == "stored":
        return str(_stored_dataset_key(session, project).id)
    return _shared_dataset_key(client, project)


@pytest.mark.usefixtures("public_dataset_hosts")
@pytest.mark.parametrize("held", ["stored", "shared login"])
def test_a_saved_dataset_key_serves_another_path_on_its_host(
    admin_client: TestClient, project: Project, db_session: Session, held: str
) -> None:
    source_id = _dataset_source_id(held, admin_client, db_session, project)

    response = admin_client.post(
        "/api/connectors",
        json=_dataset_body(
            project.id,
            "https://Rest.CourtMetrics.com:443/v1/players?season=2025",
            reuse_credentials_from_connector_id=source_id,
        ),
    )

    assert response.status_code == 200, response.text
    assert DATASET_KEY not in response.text
    created = db_session.get(ConnectorConfig, uuid.UUID(response.json()["id"]))
    source = db_session.get(ConnectorConfig, uuid.UUID(source_id))
    assert created is not None and source is not None
    if held == "shared login":
        assert created.account_id == source.account_id


@pytest.mark.usefixtures("public_dataset_hosts")
@pytest.mark.parametrize("held", ["stored", "shared login"])
def test_a_saved_dataset_key_is_refused_for_another_host(
    admin_client: TestClient, project: Project, db_session: Session, held: str
) -> None:
    source_id = _dataset_source_id(held, admin_client, db_session, project)

    response = admin_client.post(
        "/api/connectors",
        json=_dataset_body(
            project.id,
            "https://collector.example.net/v1/games",
            reuse_credentials_from_connector_id=source_id,
        ),
    )

    assert response.status_code == 403, response.text
    assert response.json()["detail"] == "This key can only be used with rest.courtmetrics.com."
    assert DATASET_KEY not in response.text


@pytest.mark.usefixtures("public_dataset_hosts")
@pytest.mark.parametrize("held", ["stored", "shared login"])
def test_a_saved_dataset_key_keeps_the_way_it_is_attached(
    admin_client: TestClient, project: Project, db_session: Session, held: str
) -> None:
    source_id = _dataset_source_id(held, admin_client, db_session, project)
    body = _dataset_body(
        project.id,
        "https://rest.courtmetrics.com/v1/echo",
        reuse_credentials_from_connector_id=source_id,
    )
    body["config"].update(auth_type="api_key_query", auth_query_param="key")

    response = admin_client.post("/api/connectors", json=body)

    assert response.status_code == 403, response.text
    assert DATASET_KEY not in response.text


@pytest.mark.usefixtures("public_dataset_hosts")
@pytest.mark.parametrize(
    "access",
    [
        {"audience": "tenant"},
        {"audience": "projects", "project_ids": [str(uuid.uuid4())]},
    ],
)
def test_a_copied_project_key_cannot_be_shared_past_its_project(
    admin_client: TestClient, project: Project, db_session: Session, access: dict
) -> None:
    source_id = str(_stored_dataset_key(db_session, project).id)

    response = admin_client.post(
        "/api/connectors",
        json=_dataset_body(
            project.id,
            "https://rest.courtmetrics.com/v1/players",
            reuse_credentials_from_connector_id=source_id,
            access=access,
        ),
    )

    assert response.status_code == 403, response.text
    assert response.json()["detail"] == (
        "A key saved in this project can only be shared within this project."
    )
