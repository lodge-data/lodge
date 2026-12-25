"""Tests for the tag CRUD endpoints."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.auth.tokens import issue_token_pair
from backend.models.access.users import User
from backend.models.assets.tags import AssetTag
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("seed_tag_assets")]


class TestCreateTag:
    def test_creates_tag(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        res = admin_client.post(
            f"/api/projects/{project.id}/tags",
            json={
                "asset_kind": "document",
                "asset_id": str(uuid.uuid4()),
                "label": "important",
                "color": "#ff0000",
            },
        )
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["label"] == "important"
        assert body["color"] == "#ff0000"
        assert body["project_id"] == str(project.id)

    def test_duplicate_label_on_same_asset_is_409(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        asset_id = str(uuid.uuid4())
        body = {
            "asset_kind": "datatable",
            "asset_id": asset_id,
            "label": "pii",
        }
        r1 = admin_client.post(f"/api/projects/{project.id}/tags", json=body)
        assert r1.status_code == 201, r1.text
        r2 = admin_client.post(f"/api/projects/{project.id}/tags", json=body)
        assert r2.status_code == 409, r2.text

    def test_empty_label_rejected(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        res = admin_client.post(
            f"/api/projects/{project.id}/tags",
            json={
                "asset_kind": "document",
                "asset_id": str(uuid.uuid4()),
                "label": "   ",
            },
        )
        assert res.status_code == 422

    def test_unknown_asset_kind_rejected(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        res = admin_client.post(
            f"/api/projects/{project.id}/tags",
            json={
                "asset_kind": "not-a-real-kind",
                "asset_id": str(uuid.uuid4()),
                "label": "x",
            },
        )
        assert res.status_code == 422

    def test_non_hex_color_rejected(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        res = admin_client.post(
            f"/api/projects/{project.id}/tags",
            json={
                "asset_kind": "document",
                "asset_id": str(uuid.uuid4()),
                "label": "x",
                "color": "red",
            },
        )
        assert res.status_code == 422

    def test_hex_color_normalized_lowercase(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        res = admin_client.post(
            f"/api/projects/{project.id}/tags",
            json={
                "asset_kind": "document",
                "asset_id": str(uuid.uuid4()),
                "label": "x",
                "color": "#ABCDEF",
            },
        )
        assert res.status_code == 201
        assert res.json()["color"] == "#abcdef"

    def test_non_owner_is_403(
        self,
        user_client: TestClient,
        project: Project,
    ) -> None:
        # ``project`` belongs to admin_user; user_client is a different,
        # non-admin account.
        res = user_client.post(
            f"/api/projects/{project.id}/tags",
            json={
                "asset_kind": "document",
                "asset_id": str(uuid.uuid4()),
                "label": "nope",
            },
        )
        assert res.status_code in (403, 404)


class TestListTags:
    def test_lists_tags_in_project(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        asset_id = str(uuid.uuid4())
        for label in ("draft", "reviewed", "published"):
            r = admin_client.post(
                f"/api/projects/{project.id}/tags",
                json={
                    "asset_kind": "document",
                    "asset_id": asset_id,
                    "label": label,
                },
            )
            assert r.status_code == 201, r.text

        res = admin_client.get(f"/api/projects/{project.id}/tags")
        assert res.status_code == 200
        labels = [t["label"] for t in res.json()]
        assert labels == ["draft", "published", "reviewed"]  # sorted asc

    def test_asset_filter(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        asset_a = str(uuid.uuid4())
        asset_b = str(uuid.uuid4())
        admin_client.post(
            f"/api/projects/{project.id}/tags",
            json={"asset_kind": "document", "asset_id": asset_a, "label": "a-only"},
        )
        admin_client.post(
            f"/api/projects/{project.id}/tags",
            json={"asset_kind": "document", "asset_id": asset_b, "label": "b-only"},
        )

        res = admin_client.get(
            f"/api/projects/{project.id}/tags",
            params={"asset_kind": "document", "asset_id": asset_a},
        )
        labels = [t["label"] for t in res.json()]
        assert labels == ["a-only"]

    def test_labels_endpoint_returns_distinct(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        # Same label on two different assets returns once.
        for asset in (str(uuid.uuid4()), str(uuid.uuid4())):
            admin_client.post(
                f"/api/projects/{project.id}/tags",
                json={"asset_kind": "document", "asset_id": asset, "label": "shared"},
            )
        admin_client.post(
            f"/api/projects/{project.id}/tags",
            json={
                "asset_kind": "document",
                "asset_id": str(uuid.uuid4()),
                "label": "solo",
                "color": "#aabbcc",
            },
        )
        res = admin_client.get(f"/api/projects/{project.id}/tags/labels")
        assert res.status_code == 200
        assert res.json() == ["shared", "solo"]
        colored = admin_client.get(f"/api/projects/{project.id}/tags/labels?include_colors=true")
        assert colored.json() == [
            {"label": "shared", "color": None},
            {"label": "solo", "color": "#aabbcc"},
        ]


class TestDeleteTag:
    def test_owner_can_delete(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        create = admin_client.post(
            f"/api/projects/{project.id}/tags",
            json={
                "asset_kind": "document",
                "asset_id": str(uuid.uuid4()),
                "label": "temp",
            },
        )
        tag_id = create.json()["id"]

        res = admin_client.delete(f"/api/tags/{tag_id}")
        assert res.status_code == 204

        # Confirm it's gone.
        remaining = db_session.get(AssetTag, uuid.UUID(tag_id))
        assert remaining is None

    def test_unknown_tag_is_404(self, admin_client: TestClient) -> None:
        res = admin_client.delete(f"/api/tags/{uuid.uuid4()}")
        assert res.status_code == 404

    def test_non_owner_cannot_delete(
        self,
        admin_client: TestClient,
        normal_user: User,
        project: Project,
        db_session: Session,
    ) -> None:
        created = admin_client.post(
            f"/api/projects/{project.id}/tags",
            json={"asset_kind": "document", "asset_id": str(uuid.uuid4()), "label": "locked"},
        )
        assert created.status_code == 201, created.text
        tag_id = created.json()["id"]

        token = issue_token_pair(normal_user).access_token
        res = admin_client.delete(
            f"/api/tags/{tag_id}", headers={"Authorization": f"Bearer {token}"}
        )
        assert res.status_code in (403, 404)
        assert db_session.get(AssetTag, uuid.UUID(tag_id)) is not None


class TestDeleteByLabel:
    def test_removes_matching_label(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        asset_id = str(uuid.uuid4())
        admin_client.post(
            f"/api/projects/{project.id}/tags",
            json={
                "asset_kind": "document",
                "asset_id": asset_id,
                "label": "vip",
            },
        )

        res = admin_client.delete(
            f"/api/projects/{project.id}/tags",
            params={
                "asset_kind": "document",
                "asset_id": asset_id,
                "label": "vip",
            },
        )
        assert res.status_code == 204

        # Confirm removed.
        list_res = admin_client.get(
            f"/api/projects/{project.id}/tags",
            params={"asset_kind": "document", "asset_id": asset_id},
        )
        assert list_res.json() == []

    def test_idempotent_when_label_absent(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        asset_id = uuid.uuid4()
        db_session.add(
            Document(
                id=asset_id,
                tenant_id=project.tenant_id,
                project_id=project.id,
                title="Untagged document",
                source_path=f"tag-test/{asset_id}",
            )
        )
        db_session.commit()
        res = admin_client.delete(
            f"/api/projects/{project.id}/tags",
            params={
                "asset_kind": "document",
                "asset_id": str(asset_id),
                "label": "ghost",
            },
        )
        assert res.status_code == 204

    def test_non_owner_is_403_or_404(
        self,
        user_client: TestClient,
        project: Project,
    ) -> None:
        res = user_client.delete(
            f"/api/projects/{project.id}/tags",
            params={
                "asset_kind": "document",
                "asset_id": str(uuid.uuid4()),
                "label": "anything",
            },
        )
        assert res.status_code in (403, 404)
