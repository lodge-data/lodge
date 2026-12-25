"""Integration tests for ``GET /api/projects/{pid}/mentionable-users``."""

from __future__ import annotations

import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.asset_comments import project_mentionable_router
from backend.api.deps import set_session_factory
from backend.core.auth.base import AuthUser
from backend.core.auth.local import hash_password
from backend.models.access.users import User
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.comments.mentions import (
    MentionableUser,
    list_mentionable_users,
)
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.conftest import DEFAULT_TEST_TENANT_ID

pytestmark = pytest.mark.integration


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_user(
    session: Session, email: str, *, display_name: str | None = None, is_admin: bool = False
) -> User:
    user = User(
        id=uuid.uuid4(),
        tenant_id=DEFAULT_TEST_TENANT_ID,
        email=email,
        display_name=display_name or email.split("@", 1)[0],
        hashed_password=hash_password("password"),
        is_active=True,
        is_admin=is_admin,
    )
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


def _add_member(session: Session, *, project: Project, user: User, role: str = "viewer") -> None:
    user.tenant_id = project.tenant_id
    session.add(user)
    session.add(
        ProjectMember(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            project_id=project.id,
            user_id=user.id,
            role_id=role_id_for_key(session, key=role, tenant_id=None),
            added_by=project.owner_id,
        )
    )
    session.commit()


@pytest.fixture(autouse=True)
def _scope_project_owner(db_session: Session, admin_user: User) -> None:
    admin_user.tenant_id = DEFAULT_TEST_TENANT_ID
    db_session.add(admin_user)
    db_session.commit()


def _bind_session(db_session: Session) -> None:
    class _Wrap:
        def __enter__(self_inner) -> Session:
            return db_session

        def __exit__(self_inner, *_args: object) -> None:
            return None

    set_session_factory(lambda: _Wrap())  # type: ignore[arg-type,return-value]


def _make_app(authed_user: User) -> FastAPI:
    app = FastAPI()
    app.include_router(project_mentionable_router, prefix="/api")
    from backend.api.auth import get_current_user

    def _stub_user() -> AuthUser:
        return AuthUser(
            user_id=str(authed_user.id),
            email=authed_user.email,
            display_name=authed_user.display_name,
            is_admin=authed_user.is_admin,
            principal_kind="user",
        )

    app.dependency_overrides[get_current_user] = _stub_user
    return app


# ---------------------------------------------------------------------------
# Service-layer
# ---------------------------------------------------------------------------


class TestListMentionableUsers:
    def test_returns_owner_and_members(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        bob = _make_user(db_session, "bob@test.local")
        carol = _make_user(db_session, "carol@test.local")
        _add_member(db_session, project=project, user=bob)
        _add_member(db_session, project=project, user=carol)
        rows = list_mentionable_users(
            db_session, project_id=project.id, tenant_id=project.tenant_id
        )
        ids = {r.user_id for r in rows}
        # Owner present without a project_members row.
        assert admin_user.id in ids
        assert bob.id in ids
        assert carol.id in ids

    def test_excludes_outsider(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        outsider = _make_user(db_session, "ghost@test.local")
        rows = list_mentionable_users(
            db_session, project_id=project.id, tenant_id=project.tenant_id
        )
        assert outsider.id not in {r.user_id for r in rows}

    def test_excludes_inactive(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        bob = _make_user(db_session, "bob@test.local")
        _add_member(db_session, project=project, user=bob)
        bob.is_active = False
        db_session.add(bob)
        db_session.commit()
        rows = list_mentionable_users(
            db_session, project_id=project.id, tenant_id=project.tenant_id
        )
        assert bob.id not in {r.user_id for r in rows}

    def test_collision_marks_token_null(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # Two project members with the SAME email local-part.
        alice1 = _make_user(db_session, "alice@one.test", display_name="Alice One")
        alice2 = _make_user(db_session, "alice@two.test", display_name="Alice Two")
        _add_member(db_session, project=project, user=alice1)
        _add_member(db_session, project=project, user=alice2)
        rows = list_mentionable_users(
            db_session, project_id=project.id, tenant_id=project.tenant_id
        )
        alice_rows = [r for r in rows if r.user_id in (alice1.id, alice2.id)]
        assert len(alice_rows) == 2
        for r in alice_rows:
            # Ambiguous → cannot @-mention; UI disables insertion.
            assert r.mention_token is None

    def test_unique_token_populated(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        bob = _make_user(db_session, "bob@test.local")
        _add_member(db_session, project=project, user=bob)
        rows = list_mentionable_users(
            db_session, project_id=project.id, tenant_id=project.tenant_id
        )
        bob_row = next(r for r in rows if r.user_id == bob.id)
        # Lowercased localpart matches the resolver's expected token.
        assert bob_row.mention_token == "bob"

    def test_collision_with_owner_token(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # Owner email is admin@test.local. A member with the same
        # local-part on a different domain MUST mark BOTH rows
        # ambiguous — the owner is included in the directory and
        # collisions span both groups.
        admin_dup = _make_user(db_session, "admin@external.test", display_name="External Admin")
        _add_member(db_session, project=project, user=admin_dup)
        rows = list_mentionable_users(
            db_session, project_id=project.id, tenant_id=project.tenant_id
        )
        owner_row = next(r for r in rows if r.user_id == admin_user.id)
        dup_row = next(r for r in rows if r.user_id == admin_dup.id)
        assert owner_row.mention_token is None
        assert dup_row.mention_token is None

    def test_empty_when_project_unknown(self, db_session: Session, admin_user: User) -> None:
        rows = list_mentionable_users(db_session, project_id=uuid.uuid4())
        assert rows == []

    def test_returns_dataclass_shape(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        rows = list_mentionable_users(
            db_session, project_id=project.id, tenant_id=project.tenant_id
        )
        assert all(isinstance(r, MentionableUser) for r in rows)
        for r in rows:
            assert r.display_name
            assert isinstance(r.user_id, uuid.UUID)
            assert not hasattr(r, "email"), (
                "Email must NOT live on the dataclass — viewer-level "
                "surface deliberately scrubs it."
            )


# ---------------------------------------------------------------------------
# Endpoint
# ---------------------------------------------------------------------------


class TestEndpoint:
    def test_owner_can_read(self, db_session: Session, project: Project, admin_user: User) -> None:
        bob = _make_user(db_session, "bob@test.local")
        _add_member(db_session, project=project, user=bob)
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        resp = client.get(f"/api/projects/{project.id}/mentionable-users")
        assert resp.status_code == 200
        data = resp.json()
        ids = {row["user_id"] for row in data}
        assert str(bob.id) in ids
        assert str(admin_user.id) in ids

    def test_member_can_read(
        self, db_session: Session, project: Project, admin_user: User, normal_user: User
    ) -> None:
        # Non-owner viewer should be able to read the picker so they
        # can compose @-mentions.
        _add_member(db_session, project=project, user=normal_user, role="viewer")
        _bind_session(db_session)
        client = TestClient(_make_app(normal_user))
        resp = client.get(f"/api/projects/{project.id}/mentionable-users")
        assert resp.status_code == 200

    def test_outsider_gets_404(
        self, db_session: Session, project: Project, admin_user: User, normal_user: User
    ) -> None:
        # normal_user is NOT a member; must get the project-anti-
        # enumeration 404 (NOT 403).
        _bind_session(db_session)
        client = TestClient(_make_app(normal_user))
        resp = client.get(f"/api/projects/{project.id}/mentionable-users")
        assert resp.status_code == 404

    def test_unknown_project_404(self, db_session: Session, admin_user: User) -> None:
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        resp = client.get(f"/api/projects/{uuid.uuid4()}/mentionable-users")
        assert resp.status_code == 404

    def test_response_shape_matches_dto(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        bob = _make_user(db_session, "bob@test.local")
        _add_member(db_session, project=project, user=bob)
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        resp = client.get(f"/api/projects/{project.id}/mentionable-users")
        assert resp.status_code == 200
        rows = resp.json()
        assert isinstance(rows, list)
        # Email is intentionally NOT on the response — viewer-level
        # surface scrubs it for HIPAA / FERPA / ITAR posture. A
        # regression that adds it back must update this test (and
        # justify the security-posture shift in the change description).
        for row in rows:
            assert set(row.keys()) == {
                "user_id",
                "display_name",
                "mention_token",
            }
            assert "email" not in row

    def test_response_never_includes_email(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # Defense-in-depth regression on the email-scrub posture.
        bob = _make_user(db_session, "bob@test.local")
        _add_member(db_session, project=project, user=bob)
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        resp = client.get(f"/api/projects/{project.id}/mentionable-users")
        # The literal email string must not appear anywhere in the
        # raw JSON response — even if a future field accidentally
        # serialized it (e.g. inside a nested dict).
        assert "bob@test.local" not in resp.text

    def test_collision_surfaces_null_token(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        a1 = _make_user(db_session, "alice@one.test")
        a2 = _make_user(db_session, "alice@two.test")
        _add_member(db_session, project=project, user=a1)
        _add_member(db_session, project=project, user=a2)
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        resp = client.get(f"/api/projects/{project.id}/mentionable-users")
        assert resp.status_code == 200
        rows = resp.json()
        for row in rows:
            if row["user_id"] in (str(a1.id), str(a2.id)):
                assert row["mention_token"] is None
