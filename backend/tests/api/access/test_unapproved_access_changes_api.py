"""Access changes nobody approved reach Setup and the access projects list, only for reviewers."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.access.view_as import AccessCheckState
from backend.models.base import utcnow
from backend.models.projects.projects import Project
from backend.modules.permissions import add_member
from backend.tests.support.http_fixtures import _token_for

pytestmark = pytest.mark.integration

_CHANGE = {"group": "entity:touchpoint_summary", "gained": ["r1", "r2"], "lost": []}


def _failing_check(db_session: Session, project: Project) -> None:
    """A check listing three persona drifts that read as two changes on the Checks screen."""
    db_session.add(
        AccessCheckState(
            project_id=project.id,
            status="failing",
            fingerprint="f" * 64,
            checked_at=utcnow(),
            result={
                "drift": [
                    {**_CHANGE, "persona_id": "p1", "persona": "Ana"},
                    {**_CHANGE, "persona_id": "p2", "persona": "Ben", "gained": ["r2", "r1"]},
                    {**_CHANGE, "persona_id": "p3", "persona": "Cy", "gained": ["r3"]},
                ],
                "violations": [],
            },
        )
    )
    db_session.commit()


def test_setup_counts_unapproved_changes_for_a_reviewer(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    assert (
        admin_client.get(f"/api/projects/{project.id}/setup").json()["unapproved_access_changes"]
        == 0
    )
    _failing_check(db_session, project)

    state = admin_client.get(f"/api/projects/{project.id}/setup").json()

    assert state["unapproved_access_changes"] == 2


def test_setup_hides_the_count_from_someone_who_cannot_accept(
    client: TestClient, db_session: Session, project: Project, normal_user: User
) -> None:
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="editor")
    db_session.commit()
    _failing_check(db_session, project)
    client.headers.update({"Authorization": f"Bearer {_token_for(normal_user)}"})

    response = client.get(f"/api/projects/{project.id}/setup")

    assert response.status_code == 200, response.text
    assert response.json()["unapproved_access_changes"] == 0


def test_access_projects_list_counts_unapproved_changes(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _failing_check(db_session, project)

    response = admin_client.get(
        "/api/admin/access/projects", headers={"X-Tenant-Id": str(project.tenant_id)}
    )

    assert response.status_code == 200, response.text
    counts = {row["id"]: row["unapproved_changes"] for row in response.json()["projects"]}
    assert counts[str(project.id)] == 2
