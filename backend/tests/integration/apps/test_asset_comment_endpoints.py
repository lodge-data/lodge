from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.assets.comments import AssetComment
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.comments import post_comment
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.integration.apps.asset_comments_test_helpers import (
    bind_session,
    make_app,
    seed_publication,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("acting_admin")]


class TestCommentEndpoints:
    def test_post_then_get(self, db_session: Session, project: Project, admin_user: User) -> None:
        pub = seed_publication(db_session, project)
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.post(
            f"/api/assets/published_dataset/{pub.id}/comments",
            json={"body": "first comment"},
        )
        assert res.status_code == 201
        assert res.json()["body"] == "first comment"
        res2 = client.get(f"/api/assets/published_dataset/{pub.id}/comments")
        assert res2.status_code == 200
        assert len(res2.json()) == 1

    def test_post_unknown_asset_kind_422(self, db_session: Session, admin_user: User) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.post(
            f"/api/assets/not_a_kind/{uuid.uuid4()}/comments",
            json={"body": "x"},
        )
        assert res.status_code == 422

    def test_post_missing_asset_404(self, db_session: Session, admin_user: User) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.post(
            f"/api/assets/published_dataset/{uuid.uuid4()}/comments",
            json={"body": "x"},
        )
        # Asset missing → 404 (anti-enumeration: same shape as
        # no-project-access).
        assert res.status_code == 404

    def test_post_no_project_access_404(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
        normal_user: User,
    ) -> None:
        # normal_user is not admin and not the project owner →
        # verify_project_access raises 404.
        pub = seed_publication(db_session, project)
        bind_session(db_session)
        client = TestClient(make_app(normal_user))
        res = client.post(
            f"/api/assets/published_dataset/{pub.id}/comments",
            json={"body": "x"},
        )
        assert res.status_code == 404

    def test_patch_round_trip(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = seed_publication(db_session, project)
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.post(
            f"/api/assets/published_dataset/{pub.id}/comments",
            json={"body": "original"},
        )
        comment_id = res.json()["id"]
        res2 = client.patch(
            f"/api/comments/{comment_id}",
            json={"body": "updated"},
        )
        assert res2.status_code == 200
        body = res2.json()
        assert body["body"] == "updated"
        assert body["edited_at"] is not None

    def test_patch_by_non_author_403(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
        normal_user: User,
    ) -> None:
        # admin posts; normal_user (with project access via
        # ownership reassign) tries to edit. We simulate by
        # making normal_user the project owner.
        project.owner_id = normal_user.id
        db_session.add(project)
        db_session.commit()
        pub = seed_publication(db_session, project)
        # admin posts the comment.
        bind_session(db_session)
        client_admin = TestClient(make_app(admin_user))
        res = client_admin.post(
            f"/api/assets/published_dataset/{pub.id}/comments",
            json={"body": "admin's words"},
        )
        comment_id = res.json()["id"]
        # normal_user (now owner; has project access) tries to edit.
        client_normal = TestClient(make_app(normal_user))
        res2 = client_normal.patch(
            f"/api/comments/{comment_id}",
            json={"body": "hijacked"},
        )
        assert res2.status_code == 403

    def test_delete_by_author(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = seed_publication(db_session, project)
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.post(
            f"/api/assets/published_dataset/{pub.id}/comments",
            json={"body": "self-delete"},
        )
        comment_id = res.json()["id"]
        res2 = client.delete(f"/api/comments/{comment_id}")
        assert res2.status_code == 204
        # List no longer returns the deleted comment.
        res3 = client.get(f"/api/assets/published_dataset/{pub.id}/comments")
        assert res3.json() == []

    def test_delete_by_non_author_non_admin_403(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
        normal_user: User,
    ) -> None:
        # Make normal_user the project owner so they have access.
        project.owner_id = normal_user.id
        db_session.add(project)
        db_session.commit()
        pub = seed_publication(db_session, project)
        bind_session(db_session)
        client_admin = TestClient(make_app(admin_user))
        res = client_admin.post(
            f"/api/assets/published_dataset/{pub.id}/comments",
            json={"body": "admin's words"},
        )
        comment_id = res.json()["id"]
        client_normal = TestClient(make_app(normal_user))
        res2 = client_normal.delete(f"/api/comments/{comment_id}")
        assert res2.status_code == 403

    def test_patch_no_project_access_404(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
        normal_user: User,
    ) -> None:
        # admin posts on a project owned by admin. normal_user
        # has no access to the project. PATCH from normal_user
        # gets 404 (anti-enumeration: same as missing comment).
        pub = seed_publication(db_session, project)
        bind_session(db_session)
        client_admin = TestClient(make_app(admin_user))
        res = client_admin.post(
            f"/api/assets/published_dataset/{pub.id}/comments",
            json={"body": "private to project"},
        )
        comment_id = res.json()["id"]
        client_normal = TestClient(make_app(normal_user))
        res2 = client_normal.patch(
            f"/api/comments/{comment_id}",
            json={"body": "stolen"},
        )
        assert res2.status_code == 404

    def test_get_pagination_caps(self, db_session: Session, admin_user: User) -> None:
        # FastAPI Query bounds — limit > 200 is rejected at the
        # framework layer (422), not silently capped.
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.get(
            f"/api/assets/published_dataset/{uuid.uuid4()}/comments",
            params={"limit": 1000},
        )
        assert res.status_code == 422

    def test_post_empty_body_422(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = seed_publication(db_session, project)
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.post(
            f"/api/assets/published_dataset/{pub.id}/comments",
            json={"body": ""},
        )
        # FastAPI's Field(min_length=1) catches at the framework
        # layer.
        assert res.status_code == 422

    def test_project_member_viewer_can_post(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
        normal_user: User,
    ) -> None:
        # /security regression: switching from verify_project_access
        # (owner-only) to verify_project_role(viewer) means project
        # MEMBERS — not just owners — can comment. Without this fix
        # an editor on a shared project would get false-404.
        pub = seed_publication(db_session, project)
        # Make normal_user a viewer-role member of the project
        # owned by admin_user.
        db_session.add(
            ProjectMember(
                id=uuid.uuid4(),
                project_id=project.id,
                user_id=normal_user.id,
                role_id=role_id_for_key(db_session, key="viewer", tenant_id=None),
                added_by=admin_user.id,
            )
        )
        db_session.commit()
        bind_session(db_session)
        client = TestClient(make_app(normal_user))
        res = client.post(
            f"/api/assets/published_dataset/{pub.id}/comments",
            json={"body": "viewer can comment"},
        )
        assert res.status_code == 201

    def test_post_response_omits_deleted_at(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # /security regression: deleted_at is internal state, not
        # in the response model.
        pub = seed_publication(db_session, project)
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.post(
            f"/api/assets/published_dataset/{pub.id}/comments",
            json={"body": "x"},
        )
        body = res.json()
        assert "deleted_at" not in body

    def test_cascade_on_user_delete(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # author_id FK CASCADE: deleting the user deletes their
        # comments. (Use an ephemeral user without owned projects
        # so the user-delete itself isn't blocked.)
        ephemeral = User(
            id=uuid.uuid4(),
            email=f"comment-cascade-{uuid.uuid4()}@test.local",
            display_name="comment-cascade",
            is_active=True,
            is_admin=False,
            auth_provider="local",
            hashed_password=None,
        )
        db_session.add(ephemeral)
        db_session.commit()
        pub = seed_publication(db_session, project)
        row = post_comment(
            db_session,
            author_id=ephemeral.id,
            asset_kind="published_dataset",
            asset_id=pub.id,
            body="will be cascaded",
        )
        comment_id = row.id
        db_session.commit()
        db_session.delete(ephemeral)
        db_session.commit()
        assert db_session.get(AssetComment, comment_id) is None
