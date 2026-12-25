"""Admin engagement read routes: the operator's view of the journey plan."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.agent_engagements.service import create_engagement, park_gate

pytestmark = pytest.mark.integration


def _engagement(db_session: Session, project: Project, admin_user: User):
    engagement = create_engagement(
        db_session,
        project=project,
        name="Parish outreach engagement",
        goal="Directory data to a governed outreach deliverable.",
        actor=None,
        actor_id=admin_user.id,
    )
    park_gate(
        db_session,
        engagement=engagement,
        gate_key="activate-automation",
        title="Activate the outreach automation",
        gate_kind="operator_input",
        detail="Sandbox test passed; activation is the operator's call.",
        actor=None,
        actor_id=admin_user.id,
    )
    db_session.commit()
    db_session.refresh(engagement)
    return engagement


def test_list_engagements(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    engagement = _engagement(db_session, project, admin_user)

    response = admin_client.get(f"/api/admin/engagements?project_id={project.id}")

    assert response.status_code == 200, response.text
    rows = response.json()
    assert [row["id"] for row in rows] == [str(engagement.id)]
    assert rows[0]["open_gate_count"] == 1
    assert rows[0]["current_stage"] == "intake"


def test_get_engagement_and_project_scoping(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    engagement = _engagement(db_session, project, admin_user)

    response = admin_client.get(f"/api/admin/engagements/{engagement.id}?project_id={project.id}")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["name"] == "Parish outreach engagement"
    assert body["gates"][0]["gate_kind"] == "operator_input"

    missing = admin_client.get(f"/api/admin/engagements/{uuid.uuid4()}?project_id={project.id}")
    assert missing.status_code == 404
