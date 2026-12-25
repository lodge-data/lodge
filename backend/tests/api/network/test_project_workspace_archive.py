from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.tests.api.apps.project_workspace_test_helpers import seed_workspace_assets

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


class TestWorkspaceArchive:
    def _archive_one_document(self, session: Session, project: Project) -> uuid.UUID:
        doc = session.scalars(
            select(Document).where(Document.project_id == project.id)
        ).first()
        assert doc is not None
        doc.archived_at = datetime.now(timezone.utc)
        session.add(doc)
        session.commit()
        return doc.id

    def test_hides_archived_by_default(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        seed_workspace_assets(db_session, project)
        archived_id = self._archive_one_document(db_session, project)

        response = admin_client.get(f"/api/projects/{project.id}/workspace")
        assert response.status_code == 200
        body = response.json()
        ids = {a["id"] for a in body["assets"]}
        assert str(archived_id) not in ids

    def test_entity_rows_include_entity_type(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        seed_workspace_assets(db_session, project)

        response = admin_client.get(f"/api/projects/{project.id}/workspace")
        assert response.status_code == 200
        assets = response.json()["assets"]
        entity = next(asset for asset in assets if asset["kind"] == "entity")
        document = next(asset for asset in assets if asset["kind"] == "document")
        assert entity["entity_type"] == "person"
        assert document["entity_type"] is None

    def test_include_archived_shows_them(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        seed_workspace_assets(db_session, project)
        archived_id = self._archive_one_document(db_session, project)

        response = admin_client.get(
            f"/api/projects/{project.id}/workspace",
            params={"include_archived": "true"},
        )
        ids = {a["id"] for a in response.json()["assets"]}
        assert str(archived_id) in ids

    def test_facet_counts_respect_archived_flag(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        seed_workspace_assets(db_session, project)
        self._archive_one_document(db_session, project)

        default_counts = {
            f["kind"]: f["count"]
            for f in admin_client.get(f"/api/projects/{project.id}/workspace").json()["facets"]
        }
        assert default_counts["document"] == 0

        included_counts = {
            f["kind"]: f["count"]
            for f in admin_client.get(
                f"/api/projects/{project.id}/workspace",
                params={"include_archived": "true"},
            ).json()["facets"]
        }
        assert included_counts["document"] == 1

    def test_total_respects_archived_flag(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        seed_workspace_assets(db_session, project)
        self._archive_one_document(db_session, project)

        default_total = admin_client.get(f"/api/projects/{project.id}/workspace").json()["total"]
        included_total = admin_client.get(
            f"/api/projects/{project.id}/workspace",
            params={"include_archived": "true"},
        ).json()["total"]
        assert included_total == default_total + 1
