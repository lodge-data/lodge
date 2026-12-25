"""Integration tests for asset presence endpoints."""

from __future__ import annotations

import uuid
from unittest.mock import patch

import fakeredis
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration

_FAKE_REDIS = fakeredis.FakeRedis()


@pytest.fixture(autouse=True)
def reset_redis():
    _FAKE_REDIS.flushall()
    with patch("backend.api.assets.presence.get_redis", return_value=_FAKE_REDIS):
        yield


def _presence_url(project: Project, kind: str = "document") -> tuple[uuid.UUID, str]:
    """Create a document in the project and return (asset_id, URL prefix)."""
    return uuid.uuid4(), f"/api/assets/{kind}"


class TestPresencePut:
    def test_heartbeat_returns_204(
        self, admin_client: TestClient, db_session: Session, project: Project
    ) -> None:
        from backend.models.documents.documents import Document

        doc = Document(
            id=uuid.uuid4(),
            project_id=project.id,
            title="Test doc",
            source_path="s3://test/doc.txt",
        )
        db_session.add(doc)
        db_session.commit()

        res = admin_client.put(f"/api/assets/document/{doc.id}/presence")
        assert res.status_code == 204, res.text

    def test_missing_asset_returns_404(self, admin_client: TestClient) -> None:
        res = admin_client.put(f"/api/assets/document/{uuid.uuid4()}/presence")
        assert res.status_code == 404

    def test_unauthenticated_returns_401(self, client: TestClient) -> None:
        res = client.put(f"/api/assets/document/{uuid.uuid4()}/presence")
        assert res.status_code == 401


class TestPresenceGet:
    def test_get_returns_viewers(
        self, admin_client: TestClient, db_session: Session, project: Project
    ) -> None:
        from backend.models.documents.documents import Document

        doc = Document(
            id=uuid.uuid4(),
            project_id=project.id,
            title="Test doc",
            source_path="s3://test/doc.txt",
        )
        db_session.add(doc)
        db_session.commit()

        # Heartbeat first to seed presence.
        admin_client.put(f"/api/assets/document/{doc.id}/presence")

        res = admin_client.get(f"/api/assets/document/{doc.id}/presence")
        assert res.status_code == 200, res.text
        body = res.json()
        assert "viewers" in body
        assert len(body["viewers"]) >= 1
        viewer = body["viewers"][0]
        assert "user_id" in viewer
        assert "display_name" in viewer
        assert "last_seen_at" in viewer

    def test_get_missing_asset_returns_404(self, admin_client: TestClient) -> None:
        res = admin_client.get(f"/api/assets/document/{uuid.uuid4()}/presence")
        assert res.status_code == 404


class TestPresenceDelete:
    def test_leave_returns_204(
        self, admin_client: TestClient, db_session: Session, project: Project
    ) -> None:
        from backend.models.documents.documents import Document

        doc = Document(
            id=uuid.uuid4(),
            project_id=project.id,
            title="Test doc",
            source_path="s3://test/doc.txt",
        )
        db_session.add(doc)
        db_session.commit()

        # Heartbeat then leave.
        admin_client.put(f"/api/assets/document/{doc.id}/presence")
        res = admin_client.delete(f"/api/assets/document/{doc.id}/presence")
        assert res.status_code == 204

    def test_leave_idempotent_when_no_presence(
        self, admin_client: TestClient, db_session: Session, project: Project
    ) -> None:
        from backend.models.documents.documents import Document

        doc = Document(
            id=uuid.uuid4(),
            project_id=project.id,
            title="Test doc",
            source_path="s3://test/doc.txt",
        )
        db_session.add(doc)
        db_session.commit()

        # Leave without prior heartbeat — should not error.
        res = admin_client.delete(f"/api/assets/document/{doc.id}/presence")
        assert res.status_code == 204
