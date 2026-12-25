"""An ordinary project member can still read connectors.

Every other connector API test authenticates as an admin client. That is a real
hole: re-gating connector create, sync, disconnect, update, the OAuth flow or
credential rotation onto write- or govern-grade capabilities locks out every
ordinary member, and the suite stays green unless a test asks as a member.

``project_role_labels.storage_project_role`` is why the mistake is easy to make:
``member``, ``viewer`` AND ``editor`` all map to the stored role ``"viewer"``, so
"viewer" is not a read-only tier, it is the storage role for **every** non-admin
project member. Anything above read grade on a connector route is therefore
admin-only in practice.

These tests exist so the next change to a connector gate has to answer the
question the suite could not previously ask. They deliberately use ``user_client``
(a plain member), never ``admin_client``.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.permissions.role_lookup import role_id_for_key

pytestmark = pytest.mark.integration


@pytest.fixture
def member_of_project(
    db_session: Session,
    project: Project,
    normal_user: User,
    admin_user: User,
) -> None:
    """The role an ordinary member actually gets: stored ``viewer``."""
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="viewer", tenant_id=None),
            added_by=admin_user.id,
        )
    )
    db_session.commit()


def test_a_member_can_list_connectors(
    user_client: TestClient,
    project: Project,
    connector: ConnectorConfig,
    member_of_project: None,
) -> None:
    response = user_client.get("/api/connectors", params={"project_id": str(project.id)})

    assert response.status_code == 200, response.text
    body = response.json()
    assert [row["id"] for row in body] == [str(connector.id)]
    # The member sees the connector's real content, not a stub: the gate decides
    # reachability, and nothing downstream of it redacts for a plain member.
    assert body[0]["display_name"] == "Test Drive"


def test_a_member_can_read_one_connector(
    user_client: TestClient,
    connector: ConnectorConfig,
    member_of_project: None,
) -> None:
    response = user_client.get(f"/api/connectors/{connector.id}")

    assert response.status_code == 200, response.text
    assert response.json()["id"] == str(connector.id)


def test_a_non_member_gets_404_not_403(
    user_client: TestClient,
    project: Project,
    connector: ConnectorConfig,
) -> None:
    """No ``member_of_project`` fixture: this caller has no role on the project.

    404 rather than 403 is the anti-enumeration contract the project surfaces
    keep -- a 403 would confirm the connector exists to someone who cannot reach
    the project it belongs to.
    """
    assert (
        user_client.get("/api/connectors", params={"project_id": str(project.id)}).status_code
        == 404
    )
    assert user_client.get(f"/api/connectors/{connector.id}").status_code == 404


def test_a_missing_connector_is_404_for_a_member(
    user_client: TestClient,
    member_of_project: None,
) -> None:
    assert user_client.get(f"/api/connectors/{uuid.uuid4()}").status_code == 404
