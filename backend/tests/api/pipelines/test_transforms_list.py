"""Tests for the project-scoped transforms list endpoint
(transform-UI-surface PR)."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.models.transforms import Transform

pytestmark = pytest.mark.integration


def _seed(
    db_session: Session,
    project: Project,
    *,
    display_name: str,
    archived: bool = False,
) -> Transform:
    t = Transform(
        id=uuid.uuid4(),
        project_id=project.id,
        display_name=display_name,
        kind="sql",
        source_code="SELECT 1",
        archived_at=datetime.now(timezone.utc) if archived else None,
    )
    db_session.add(t)
    db_session.commit()
    db_session.refresh(t)
    return t


class TestListEndpoint:
    def test_list_returns_active_transforms_newest_first(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        a = _seed(db_session, project, display_name="alpha")
        b = _seed(db_session, project, display_name="beta")
        # Newest-first ordering: ``b`` was created after ``a``.
        res = admin_client.get(f"/api/projects/{project.id}/transforms")
        assert res.status_code == 200, res.text
        rows = res.json()
        assert [r["id"] for r in rows] == [str(b.id), str(a.id)]

    def test_list_excludes_archived_by_default(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        active = _seed(db_session, project, display_name="active")
        _seed(db_session, project, display_name="zombie", archived=True)
        res = admin_client.get(f"/api/projects/{project.id}/transforms")
        assert res.status_code == 200
        ids = {r["id"] for r in res.json()}
        assert ids == {str(active.id)}

    def test_list_include_archived_flag(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        active = _seed(db_session, project, display_name="active")
        zombie = _seed(db_session, project, display_name="zombie", archived=True)
        res = admin_client.get(f"/api/projects/{project.id}/transforms?include_archived=true")
        assert res.status_code == 200
        ids = {r["id"] for r in res.json()}
        assert ids == {str(active.id), str(zombie.id)}

    def test_list_can_omit_source_code(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        _seed(db_session, project, display_name="source-heavy")

        res = admin_client.get(
            f"/api/projects/{project.id}/transforms?include_source=false"
        )

        assert res.status_code == 200, res.text
        rows = res.json()
        assert len(rows) == 1
        assert rows[0]["source_code"] == ""

    def test_unknown_project_404(
        self,
        admin_client: TestClient,
        async_redis,
    ) -> None:
        res = admin_client.get(f"/api/projects/{uuid.uuid4()}/transforms")
        assert res.status_code in (403, 404)

    def test_non_owner_rejected(
        self,
        admin_client: TestClient,
        async_redis,
        normal_user,
        db_session: Session,
        project: Project,
    ) -> None:
        import backend.core.auth.tokens as tokens

        _seed(db_session, project, display_name="t1")
        original_auth = admin_client.headers.get("Authorization")
        non_admin_token = tokens.issue_token_pair(normal_user).access_token
        admin_client.headers.update({"Authorization": f"Bearer {non_admin_token}"})
        try:
            res = admin_client.get(f"/api/projects/{project.id}/transforms")
            assert res.status_code in (403, 404)
        finally:
            if original_auth is not None:
                admin_client.headers["Authorization"] = original_auth
            else:
                admin_client.headers.pop("Authorization", None)
