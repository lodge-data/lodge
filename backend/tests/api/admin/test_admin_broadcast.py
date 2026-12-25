"""Integration tests for admin/project-scoped broadcast messages."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.communications.broadcast_messages import BroadcastMessage
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.permissions.role_lookup import role_id_for_key

pytestmark = pytest.mark.integration


class TestProjectScopedBroadcasts:
    def test_create_project_broadcast_returns_project_label(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        res = admin_client.post(
            "/api/admin/broadcast",
            json={
                "message": "Project maintenance tonight",
                "severity": "warning",
                "target_audience": "authenticated",
                "project_id": str(project.id),
            },
        )

        assert res.status_code == 201, res.text
        body = res.json()
        assert body["project_id"] == str(project.id)
        assert body["project_name"] == project.name

        listed = admin_client.get("/api/admin/broadcast")
        assert listed.status_code == 200
        rows = listed.json()
        assert rows[0]["project_id"] == str(project.id)
        assert rows[0]["project_name"] == project.name

    def test_create_rejects_unknown_project(self, admin_client: TestClient) -> None:
        res = admin_client.post(
            "/api/admin/broadcast",
            json={
                "message": "No such project",
                "project_id": str(uuid.uuid4()),
            },
        )

        assert res.status_code == 404

    def test_authenticated_project_scope_requires_project_access(
        self,
        admin_client: TestClient,
        user_client: TestClient,
        project: Project,
    ) -> None:
        admin_client.post(
            "/api/admin/broadcast",
            json={
                "message": "Project-only",
                "target_audience": "authenticated",
                "project_id": str(project.id),
            },
        )

        res = user_client.get(f"/api/broadcast/active/authenticated?project_id={project.id}")

        assert res.status_code == 404

    def test_project_member_receives_global_and_project_broadcasts(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
        admin_user: User,
    ) -> None:
        db_session.add(
            ProjectMember(
                project_id=project.id,
                user_id=normal_user.id,
                role_id=role_id_for_key(db_session, key="viewer", tenant_id=None),
                added_by=admin_user.id,
            )
        )
        db_session.add(
            BroadcastMessage(
                message="Global notice",
                target_audience="authenticated",
            )
        )
        db_session.add(
            BroadcastMessage(
                message="Project notice",
                target_audience="authenticated",
                project_id=project.id,
                tenant_id=project.tenant_id,
            )
        )
        db_session.commit()

        global_res = user_client.get("/api/broadcast/active/authenticated")
        scoped_res = user_client.get(f"/api/broadcast/active/authenticated?project_id={project.id}")

        assert global_res.status_code == 200
        assert {row["message"] for row in global_res.json()} == {"Global notice"}
        assert scoped_res.status_code == 200
        assert {row["message"] for row in scoped_res.json()} == {
            "Global notice",
            "Project notice",
        }
