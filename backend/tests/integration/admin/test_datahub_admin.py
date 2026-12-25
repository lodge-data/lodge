"""Integration tests for DataHub admin endpoints."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.publishing import PublishedDataset
from backend.modules.interop import ASPECT_DATASET_PROPERTIES
from backend.tests.integration.misc.datahub_test_helpers import (
    bind_session,
    make_app,
    seed_project,
    seed_publication,
)

pytestmark = pytest.mark.integration


class TestPreviewEndpoint:
    def test_preview_returns_mcp_json(self, db_session: Session, admin_user: User) -> None:
        project = seed_project(db_session, admin_user)
        pub = seed_publication(
            db_session,
            owner=admin_user,
            project=project,
            citation_metadata={"title": "X"},
        )
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.get(f"/api/admin/datahub/preview/{pub.id}")
        assert res.status_code == 200
        body = res.json()
        # URN format pinned.
        assert body["urn"].startswith("urn:li:dataset:(urn:li:dataPlatform:")
        # At least datasetProperties; ownership only when an
        # owner email is resolvable (admin_user has one).
        aspect_names = [a["proposal"]["aspectName"] for a in body["aspects"]]
        assert ASPECT_DATASET_PROPERTIES in aspect_names

    def test_preview_unknown_publication_404(self, db_session: Session, admin_user: User) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.get(f"/api/admin/datahub/preview/{uuid.uuid4()}")
        assert res.status_code == 404

    def test_preview_cross_tenant_404(self, db_session: Session, admin_user: User) -> None:
        # Publication belongs to tenant A; admin caller has no
        # X-Tenant-Id → contextvar None. 404, not 403.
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
        res = client.get(f"/api/admin/datahub/preview/{pub.id}")
        assert res.status_code == 404

    def test_preview_response_omits_token(self, db_session: Session, admin_user: User) -> None:
        # /security regression: bearer token must NOT round-trip
        # through the browser. A future change adding token to
        # the response model would be a regression — pin the
        # omission here.
        project = seed_project(db_session, admin_user)
        pub = seed_publication(db_session, owner=admin_user, project=project)
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.get(f"/api/admin/datahub/preview/{pub.id}")
        assert res.status_code == 200
        body = res.json()
        # Token must not appear under any key shape.
        assert "token" not in body
        assert "datahub_token" not in body
        assert "Authorization" not in str(body)


class TestPushEndpoint:
    def test_push_requires_publication(self, db_session: Session, admin_user: User) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.post(f"/api/admin/datahub/push/{uuid.uuid4()}")
        assert res.status_code == 404
