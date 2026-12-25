"""Tests for the admin project inventory endpoint."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlmodel import Session

from backend.api.admin.platform.projects import _load_project_inventory
from backend.app_database import engine
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.permissions.role_lookup import role_id_for_key


def test_admin_projects_include_operational_summary(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    normal_user: User,
) -> None:
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="viewer", tenant_id=None),
        )
    )
    db_session.add(
        Document(
            title="active-doc",
            source_path="local://active-doc",
            mime_type="text/plain",
            project_id=project.id,
        )
    )
    db_session.add(
        Document(
            title="archived-doc",
            source_path="local://archived-doc",
            mime_type="text/plain",
            project_id=project.id,
            archived_at=datetime.now(timezone.utc),
        )
    )
    db_session.commit()

    res = admin_client.get("/api/admin/projects", params={"view": "full"})

    assert res.status_code == 200, res.text
    body = res.json()
    row = next(item for item in body if item["id"] == str(project.id))
    assert row["owner_display_name"] == admin_user.display_name
    assert row["owner_email"] == admin_user.email
    assert row["member_count"] == 1
    assert row["active_asset_count"] >= 1
    assert row["archived_asset_count"] >= 1
    assert row["created_at"] is not None
    assert row["updated_at"] is not None


def test_admin_projects_default_view_skips_inventory(
    admin_client: TestClient, project: Project
) -> None:
    """The default (picker) view lists every project without the asset union."""

    response = admin_client.get("/api/admin/projects")
    assert response.status_code == 200, response.text
    rows = {row["id"]: row for row in response.json()}
    assert str(project.id) in rows
    assert rows[str(project.id)]["active_asset_count"] == 0
    assert rows[str(project.id)]["archived_asset_count"] == 0
    assert rows[str(project.id)]["name"] == project.name


def test_admin_projects_reject_non_admin(user_client: TestClient) -> None:
    res = user_client.get("/api/admin/projects")

    assert res.status_code == 403


def test_admin_project_inventory_query_count_does_not_grow_per_project(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    second_project = Project(
        name="second inventory project",
        owner_id=admin_user.id,
        tenant_id=project.tenant_id,
    )
    db_session.add(second_project)
    db_session.commit()
    db_session.refresh(second_project)

    def query_count(projects: list[Project]) -> int:
        statements: list[str] = []

        def record_statement(
            _connection: object,
            _cursor: object,
            statement: str,
            _parameters: object,
            _context: object,
            _executemany: bool,
        ) -> None:
            if statement.lstrip().upper().startswith("SELECT"):
                statements.append(statement)

        event.listen(engine, "before_cursor_execute", record_statement)
        try:
            _load_project_inventory(db_session, projects)
        finally:
            event.remove(engine, "before_cursor_execute", record_statement)
        return len(statements)

    # The counts come from a database function that checks its caller.
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
    ):
        one_project_queries = query_count([project])
        assert one_project_queries <= 5
        assert query_count([project, second_project]) == one_project_queries
