"""Admin endpoint tests for OpenMetadata preview and push."""

from __future__ import annotations

import uuid

import pytest
import respx
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.publishing import PublishedDataset
from backend.tests.integration.misc.openmetadata_test_helpers import (
    bind_session,
    make_app,
    seed_project,
    seed_publication,
)

pytestmark = pytest.mark.integration


class TestPreviewEndpoint:
    def test_preview_returns_body(self, db_session: Session, admin_user: User) -> None:
        project = seed_project(db_session, admin_user)
        pub = seed_publication(
            db_session,
            owner=admin_user,
            project=project,
            citation_metadata={"title": "X"},
        )
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.get(f"/api/admin/openmetadata/preview/{pub.id}")
        assert res.status_code == 200
        body = res.json()
        assert body["fqn"].startswith("lodge.publication-")
        assert body["body"]["service"] == "lodge"

    def test_preview_unknown_publication_404(self, db_session: Session, admin_user: User) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.get(f"/api/admin/openmetadata/preview/{uuid.uuid4()}")
        assert res.status_code == 404

    def test_preview_cross_tenant_404(self, db_session: Session, admin_user: User) -> None:
        tenant_a = uuid.uuid4()
        project = seed_project(db_session, admin_user)
        pub = PublishedDataset(
            id=uuid.uuid4(),
            project_id=project.id,
            source_type="x",
            source_id=uuid.uuid4(),
            source_name_at_publish="src",
            published_by=admin_user.id,
            visibility="org",
            label="A",
            payload={},
            tenant_id=tenant_a,
        )
        db_session.add(pub)
        db_session.commit()
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.get(f"/api/admin/openmetadata/preview/{pub.id}")
        assert res.status_code == 404

    def test_preview_response_omits_jwt(self, db_session: Session, admin_user: User) -> None:
        project = seed_project(db_session, admin_user)
        pub = seed_publication(db_session, owner=admin_user, project=project)
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.get(f"/api/admin/openmetadata/preview/{pub.id}")
        body = res.json()
        assert "jwt" not in body
        assert "openmetadata_jwt" not in body
        assert "Authorization" not in str(body)


class TestPushEndpoint:
    def test_push_unknown_publication_404(self, db_session: Session, admin_user: User) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.post(f"/api/admin/openmetadata/push/{uuid.uuid4()}")
        assert res.status_code == 404

    def test_real_httpx_poster_issues_put_not_post(
        self,
        db_session: Session,
        admin_user: User,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from backend.config import settings as settings_obj

        monkeypatch.setattr(settings_obj, "openmetadata_enabled", True)
        monkeypatch.setattr(
            settings_obj,
            "openmetadata_url",
            "https://openmetadata.test/api",
        )
        monkeypatch.setattr(settings_obj, "openmetadata_jwt", "test-jwt")
        monkeypatch.setattr(settings_obj, "openmetadata_service_name", "lodge")

        project = seed_project(db_session, admin_user)
        pub = seed_publication(db_session, owner=admin_user, project=project)

        with respx.mock(assert_all_called=False) as router:
            route = router.put("https://openmetadata.test/api/v1/containers").respond(
                200, json={"id": "x"}
            )

            bind_session(db_session)
            client = TestClient(make_app(admin_user))
            res = client.post(f"/api/admin/openmetadata/push/{pub.id}")

        assert res.status_code == 200
        body = res.json()
        assert body["success"] is True
        assert body["fqn"].startswith("lodge.publication-")
        assert route.called, "PUT route not hit; adapter may still be issuing POST"
