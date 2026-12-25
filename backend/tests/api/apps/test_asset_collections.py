"""Integration tests for the asset collections endpoints."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.assets.collections import AssetCollection
from backend.models.projects.projects import Project


def _create_user_for_test(db_session: Session, email: str) -> User:
    user = User(
        id=uuid.uuid4(),
        email=email,
        display_name=email.split("@")[0],
        is_active=True,
        is_admin=False,
        hashed_password="x" * 60,
        auth_provider="local",
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


_FILTER_STATE = {
    "kinds": ["datatable", "document"],
    "freshness": "stale",
    "sort": "updated_at",
    "direction": "desc",
    "groupBy": "kind",
}


class TestAssetCollections:
    def test_create_returns_201_with_serialized_row(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        res = admin_client.post(
            f"/api/projects/{project.id}/collections",
            json={
                "name": "Stale data",
                "description": "Anything older than 30 days",
                "color": "#ff8800",
                "filter_state": _FILTER_STATE,
            },
        )
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["name"] == "Stale data"
        assert body["description"] == "Anything older than 30 days"
        assert body["color"] == "#ff8800"
        assert body["filter_state"] == _FILTER_STATE
        assert body["visibility"] == "project"
        assert body["archived_at"] is None

    def test_filter_state_round_trips_losslessly(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        deep = {
            "kinds": ["entity"],
            "tag": ["alpha", "beta"],
            "groupBy": "tag",
            "nested": {"sortDir": "desc", "owners": [str(uuid.uuid4())]},
            "flag": True,
            "limit": 50,
        }
        created = admin_client.post(
            f"/api/projects/{project.id}/collections",
            json={"name": "Deep", "filter_state": deep},
        ).json()
        fetched = admin_client.get(f"/api/projects/{project.id}/collections/{created['id']}").json()
        assert fetched["filter_state"] == deep

    def test_duplicate_name_within_visibility_returns_409(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        admin_client.post(
            f"/api/projects/{project.id}/collections",
            json={"name": "Dup", "filter_state": {}},
        )
        res = admin_client.post(
            f"/api/projects/{project.id}/collections",
            json={"name": "Dup", "filter_state": {}},
        )
        assert res.status_code == 409

    def test_archive_hides_from_default_list(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        created = admin_client.post(
            f"/api/projects/{project.id}/collections",
            json={"name": "Archive me", "filter_state": {}},
        ).json()

        archive = admin_client.delete(f"/api/projects/{project.id}/collections/{created['id']}")
        assert archive.status_code == 204

        visible = admin_client.get(f"/api/projects/{project.id}/collections").json()
        assert {item["name"] for item in visible} == set()

        all_rows = admin_client.get(
            f"/api/projects/{project.id}/collections?include_archived=true"
        ).json()
        assert len(all_rows) == 1
        assert all_rows[0]["archived_at"] is not None

    def test_archive_is_idempotent(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        created = admin_client.post(
            f"/api/projects/{project.id}/collections",
            json={"name": "Two-fer", "filter_state": {}},
        ).json()

        first = admin_client.delete(f"/api/projects/{project.id}/collections/{created['id']}")
        second = admin_client.delete(f"/api/projects/{project.id}/collections/{created['id']}")
        assert first.status_code == 204
        assert second.status_code == 204

    def test_patch_updates_name_color_and_filter_state(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        created = admin_client.post(
            f"/api/projects/{project.id}/collections",
            json={"name": "Original", "filter_state": {"freshness": "fresh"}},
        ).json()

        res = admin_client.patch(
            f"/api/projects/{project.id}/collections/{created['id']}",
            json={
                "name": "Renamed",
                "color": "#001122",
                "filter_state": {"freshness": "stale"},
            },
        )
        assert res.status_code == 200
        body = res.json()
        assert body["name"] == "Renamed"
        assert body["color"] == "#001122"
        assert body["filter_state"] == {"freshness": "stale"}

    def test_private_visibility_filter_hides_other_users_rows(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        # Seed a private collection owned by a third user; admin
        # (whose token the client carries) should not see it because
        # they're not the creator. Drives the visibility filter
        # without crossing client fixtures.
        third = _create_user_for_test(db_session, "third@test.local")
        admin_secret = AssetCollection(
            project_id=project.id,
            name="Third user secret",
            visibility="private",
            filter_state={},
            created_by=third.id,
        )
        admin_visible = AssetCollection(
            project_id=project.id,
            name="Admin own private",
            visibility="private",
            filter_state={},
            created_by=admin_user.id,
        )
        db_session.add(admin_secret)
        db_session.add(admin_visible)
        db_session.commit()

        listed = admin_client.get(f"/api/projects/{project.id}/collections").json()
        names = {row["name"] for row in listed}
        assert "Admin own private" in names
        assert "Third user secret" not in names

    def test_project_visibility_visible_to_owner(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        third = _create_user_for_test(db_session, "fourth@test.local")
        shared = AssetCollection(
            project_id=project.id,
            name="Team view",
            visibility="project",
            filter_state={"sort": "name"},
            created_by=third.id,
        )
        db_session.add(shared)
        db_session.commit()

        listed = admin_client.get(f"/api/projects/{project.id}/collections").json()
        assert any(row["name"] == "Team view" for row in listed)

    def test_oversized_filter_state_rejected(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        # ~64 KB of payload in filter_state, well over the 32 KB cap.
        bloat = {f"key_{i}": "x" * 1024 for i in range(64)}
        res = admin_client.post(
            f"/api/projects/{project.id}/collections",
            json={"name": "Too big", "filter_state": bloat},
        )
        assert res.status_code == 422

    def test_deeply_nested_filter_state_rejected(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        nested: dict[str, object] = {}
        cursor = nested
        for index in range(8):
            child: dict[str, object] = {}
            cursor[f"level_{index}"] = child
            cursor = child
        cursor["leaf"] = True

        res = admin_client.post(
            f"/api/projects/{project.id}/collections",
            json={"name": "Too deep", "filter_state": nested},
        )
        assert res.status_code == 422

    def test_two_users_cannot_create_same_project_visible_name(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        # First user creates a project-visible "Team view".
        admin_client.post(
            f"/api/projects/{project.id}/collections",
            json={
                "name": "Team view",
                "visibility": "project",
                "filter_state": {},
            },
        )
        # A second user attempting the same project-visible name
        # collides on the partial unique index — write directly via
        # the ORM since admin_client is the only authenticated client
        # this test has access to.
        third = _create_user_for_test(db_session, "fifth@test.local")
        clash = AssetCollection(
            project_id=project.id,
            name="Team view",
            visibility="project",
            filter_state={},
            created_by=third.id,
        )
        db_session.add(clash)
        with pytest.raises(Exception):
            db_session.commit()
        db_session.rollback()

    def test_two_users_can_each_have_a_private_collection_with_same_name(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        # Private rows are unique per (project, owner, name), so two
        # users can each have their own "Drafts".
        third = _create_user_for_test(db_session, "sixth@test.local")
        admin_drafts = AssetCollection(
            project_id=project.id,
            name="Drafts",
            visibility="private",
            filter_state={},
            created_by=admin_user.id,
        )
        third_drafts = AssetCollection(
            project_id=project.id,
            name="Drafts",
            visibility="private",
            filter_state={},
            created_by=third.id,
        )
        db_session.add(admin_drafts)
        db_session.add(third_drafts)
        db_session.commit()  # both rows persisted, no collision

    def test_non_member_access_returns_404(
        self,
        user_client: TestClient,
        project: Project,
    ) -> None:
        # user is not a project member here — list, create, and lookup
        # all return 404 (existence-hiding via verify_project_access).
        listed = user_client.get(f"/api/projects/{project.id}/collections")
        assert listed.status_code == 404

        created = user_client.post(
            f"/api/projects/{project.id}/collections",
            json={"name": "Sneak", "filter_state": {}},
        )
        assert created.status_code == 404

    def test_cross_project_lookup_returns_404(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        owned = admin_client.post(
            f"/api/projects/{project.id}/collections",
            json={"name": "Inside", "filter_state": {}},
        ).json()

        other_project_id = uuid.uuid4()
        res = admin_client.get(f"/api/projects/{other_project_id}/collections/{owned['id']}")
        assert res.status_code == 404
