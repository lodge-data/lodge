"""Integration tests for the report-builder endpoints."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.models.documents.documents import Document
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration


def _seed_document(db_session: Session, project: Project) -> Document:
    doc = Document(
        id=uuid.uuid4(),
        project_id=project.id,
        title="cited.pdf",
        source_path="/tmp/cited.pdf",
    )
    db_session.add(doc)
    db_session.commit()
    db_session.refresh(doc)
    return doc


class TestListReports:
    def test_empty_list(self, admin_client: TestClient, project: Project) -> None:
        res = admin_client.get(f"/api/projects/{project.id}/reports")
        assert res.status_code == 200
        assert res.json() == []


class TestCreateReport:
    def test_creates(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        doc = _seed_document(db_session, project)
        res = admin_client.post(
            f"/api/projects/{project.id}/reports",
            json={
                "title": "Q1 findings",
                "body_markdown": "# Summary",
                "asset_refs": [{"kind": "document", "id": str(doc.id), "label": "Fig 1"}],
            },
        )
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["title"] == "Q1 findings"
        assert body["version"] == 1
        assert len(body["asset_refs"]) == 1
        assert body["asset_refs"][0]["id"] == str(doc.id)

    def test_rejects_blank_title(self, admin_client: TestClient, project: Project) -> None:
        res = admin_client.post(
            f"/api/projects/{project.id}/reports",
            json={"title": "   "},
        )
        assert res.status_code == 422

    def test_rejects_bad_ref(self, admin_client: TestClient, project: Project) -> None:
        res = admin_client.post(
            f"/api/projects/{project.id}/reports",
            json={
                "title": "bad",
                "asset_refs": [{"kind": "document", "id": str(uuid.uuid4())}],
            },
        )
        assert res.status_code == 400
        assert "not found" in res.json()["detail"].lower()

    def test_emits_domain_event(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        res = admin_client.post(
            f"/api/projects/{project.id}/reports",
            json={"title": "audit"},
        )
        assert res.status_code == 201
        events = db_session.scalars(
            select(DomainEvent)
            .where(col(DomainEvent.verb) == "report.created")
            .where(col(DomainEvent.project_id) == project.id)
        ).all()
        assert len(events) == 1


class TestReadReport:
    def test_404_when_missing(self, admin_client: TestClient, project: Project) -> None:
        res = admin_client.get(f"/api/projects/{project.id}/reports/{uuid.uuid4()}")
        assert res.status_code == 404

    def test_round_trip(self, admin_client: TestClient, project: Project) -> None:
        create = admin_client.post(
            f"/api/projects/{project.id}/reports",
            json={"title": "t1"},
        )
        rid = create.json()["id"]
        got = admin_client.get(f"/api/projects/{project.id}/reports/{rid}")
        assert got.status_code == 200
        assert got.json()["title"] == "t1"


class TestUpdateReport:
    def test_increments_version(self, admin_client: TestClient, project: Project) -> None:
        r = admin_client.post(f"/api/projects/{project.id}/reports", json={"title": "v1"}).json()
        res = admin_client.put(
            f"/api/projects/{project.id}/reports/{r['id']}",
            json={"title": "v2"},
        )
        assert res.status_code == 200
        assert res.json()["title"] == "v2"
        assert res.json()["version"] == 2

    def test_if_match_conflict(self, admin_client: TestClient, project: Project) -> None:
        r = admin_client.post(f"/api/projects/{project.id}/reports", json={"title": "v1"}).json()
        admin_client.put(
            f"/api/projects/{project.id}/reports/{r['id']}",
            json={"title": "v2"},
        )
        res = admin_client.put(
            f"/api/projects/{project.id}/reports/{r['id']}",
            json={"title": "stale", "if_match_version": 1},
        )
        assert res.status_code == 409


class TestDeleteReport:
    def test_deletes(self, admin_client: TestClient, project: Project) -> None:
        r = admin_client.post(f"/api/projects/{project.id}/reports", json={"title": "tmp"}).json()
        res = admin_client.delete(f"/api/projects/{project.id}/reports/{r['id']}")
        assert res.status_code == 204
        assert admin_client.get(f"/api/projects/{project.id}/reports/{r['id']}").status_code == 404

    def test_delete_missing_is_idempotent(self, admin_client: TestClient, project: Project) -> None:
        res = admin_client.delete(f"/api/projects/{project.id}/reports/{uuid.uuid4()}")
        assert res.status_code == 204


class TestAccessControl:
    def test_cross_project_read_is_404(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
        admin_user,
    ) -> None:
        # Valid report id in project A, requester queries via
        # project B — must 404, not leak existence.
        other = Project(id=uuid.uuid4(), name="B", owner_id=admin_user.id)
        db_session.add(other)
        db_session.commit()
        created = admin_client.post(
            f"/api/projects/{project.id}/reports", json={"title": "A"}
        ).json()
        res = admin_client.get(f"/api/projects/{other.id}/reports/{created['id']}")
        assert res.status_code == 404
