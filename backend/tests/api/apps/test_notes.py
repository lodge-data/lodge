"""Tests for the asset-note CRUD endpoints."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.documents.documents import Document
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration


@pytest.fixture
def asset_ref(db_session: Session, project: Project) -> dict:
    document = Document(
        id=uuid.uuid4(), project_id=project.id, title="Note target", source_path="/probe/note"
    )
    db_session.add(document)
    db_session.commit()
    return {"asset_kind": "document", "asset_id": str(document.id)}


class TestGetNote:
    def test_404_when_no_note(
        self,
        admin_client: TestClient,
        project: Project,
        asset_ref: dict,
    ) -> None:
        res = admin_client.get(
            f"/api/projects/{project.id}/notes",
            params=asset_ref,
        )
        assert res.status_code == 404


class TestUpsertNote:
    def test_creates_on_first_write(
        self,
        admin_client: TestClient,
        project: Project,
        asset_ref: dict,
    ) -> None:
        ref = asset_ref
        res = admin_client.put(
            f"/api/projects/{project.id}/notes",
            json={**ref, "body": "# hello"},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["body"] == "# hello"
        assert body["version"] == 1

    def test_increments_version_on_update(
        self,
        admin_client: TestClient,
        project: Project,
        asset_ref: dict,
    ) -> None:
        ref = asset_ref
        r1 = admin_client.put(
            f"/api/projects/{project.id}/notes",
            json={**ref, "body": "v1"},
        )
        r2 = admin_client.put(
            f"/api/projects/{project.id}/notes",
            json={**ref, "body": "v2"},
        )
        assert r1.json()["version"] == 1
        assert r2.json()["version"] == 2
        assert r2.json()["body"] == "v2"

    def test_get_returns_latest(
        self,
        admin_client: TestClient,
        project: Project,
        asset_ref: dict,
    ) -> None:
        ref = asset_ref
        admin_client.put(
            f"/api/projects/{project.id}/notes",
            json={**ref, "body": "first"},
        )
        admin_client.put(
            f"/api/projects/{project.id}/notes",
            json={**ref, "body": "second"},
        )
        res = admin_client.get(f"/api/projects/{project.id}/notes", params=ref)
        assert res.status_code == 200
        assert res.json()["body"] == "second"
        assert res.json()["version"] == 2

    def test_stale_if_match_is_409(
        self,
        admin_client: TestClient,
        project: Project,
        asset_ref: dict,
    ) -> None:
        ref = asset_ref
        admin_client.put(
            f"/api/projects/{project.id}/notes",
            json={**ref, "body": "first"},
        )
        admin_client.put(
            f"/api/projects/{project.id}/notes",
            json={**ref, "body": "second"},
        )
        # Third write with an outdated if_match_version.
        res = admin_client.put(
            f"/api/projects/{project.id}/notes",
            json={**ref, "body": "third", "if_match_version": 1},
        )
        assert res.status_code == 409, res.text

    def test_matching_if_match_succeeds(
        self,
        admin_client: TestClient,
        project: Project,
        asset_ref: dict,
    ) -> None:
        ref = asset_ref
        r1 = admin_client.put(
            f"/api/projects/{project.id}/notes",
            json={**ref, "body": "v1"},
        )
        v1 = r1.json()["version"]
        r2 = admin_client.put(
            f"/api/projects/{project.id}/notes",
            json={**ref, "body": "v2", "if_match_version": v1},
        )
        assert r2.status_code == 200
        assert r2.json()["version"] == v1 + 1

    def test_body_length_cap(
        self,
        admin_client: TestClient,
        project: Project,
        asset_ref: dict,
    ) -> None:
        res = admin_client.put(
            f"/api/projects/{project.id}/notes",
            json={**asset_ref, "body": "x" * 65_537},
        )
        assert res.status_code == 422

    def test_unknown_asset_kind_rejected(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        res = admin_client.put(
            f"/api/projects/{project.id}/notes",
            json={
                "asset_kind": "not-a-kind",
                "asset_id": str(uuid.uuid4()),
                "body": "x",
            },
        )
        assert res.status_code == 422

    def test_non_owner_is_404(
        self,
        user_client: TestClient,
        project: Project,
        asset_ref: dict,
    ) -> None:
        res = user_client.put(
            f"/api/projects/{project.id}/notes",
            json={**asset_ref, "body": "nope"},
        )
        assert res.status_code == 404


class TestDeleteNote:
    def test_removes_the_note(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
        asset_ref: dict,
    ) -> None:
        ref = asset_ref
        admin_client.put(
            f"/api/projects/{project.id}/notes",
            json={**ref, "body": "removeme"},
        )
        res = admin_client.delete(f"/api/projects/{project.id}/notes", params=ref)
        assert res.status_code == 204
        # Confirm gone.
        follow = admin_client.get(f"/api/projects/{project.id}/notes", params=ref)
        assert follow.status_code == 404

    def test_idempotent_when_absent(
        self,
        admin_client: TestClient,
        project: Project,
        asset_ref: dict,
    ) -> None:
        res = admin_client.delete(
            f"/api/projects/{project.id}/notes",
            params=asset_ref,
        )
        assert res.status_code == 204

    def test_non_owner_is_404(
        self,
        user_client: TestClient,
        project: Project,
        asset_ref: dict,
    ) -> None:
        res = user_client.delete(
            f"/api/projects/{project.id}/notes",
            params=asset_ref,
        )
        assert res.status_code == 404
