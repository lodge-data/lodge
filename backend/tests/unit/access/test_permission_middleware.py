"""Tests for verify_project_capability and verify_project_access.

Covers the resolution order (sysadmin > owner > membership > none) and
the 404-on-deny contract used for anti-enumeration.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException
from sqlmodel import Session

from backend.api.deps import verify_project_access, verify_project_capability
from backend.core.auth.base import AuthUser
from backend.core.authz.builtin_roles import strongest_builtin_role_within
from backend.core.authz.resolver import resolve_project_authz
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.permissions import add_member

pytestmark = pytest.mark.unit


def _builtin_role(session, project_id, user, **kwargs):
    """The strongest built-in role the caller's resolved grant amounts to."""
    authz = resolve_project_authz(session, project_id, user, **kwargs)
    return None if authz is None else strongest_builtin_role_within(authz.capabilities)


def _make_user(db_session: Session, email: str, *, is_admin: bool = False) -> User:
    from backend.core.auth.local import hash_password

    user = User(
        id=uuid.uuid4(),
        email=email,
        display_name=email.split("@")[0],
        hashed_password=hash_password("pw"),
        is_admin=is_admin,
        is_active=True,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def _auth(user: User) -> AuthUser:
    return AuthUser(
        user_id=str(user.id),
        email=user.email,
        display_name=user.display_name or user.email,
        is_admin=user.is_admin,
    )


class TestEffectiveRole:
    def test_sysadmin_always_admin(self, db_session: Session, project: Project) -> None:
        sysadmin = _make_user(db_session, "sys@test.local", is_admin=True)
        assert _builtin_role(db_session, project.id, _auth(sysadmin)) == "admin"

    def test_owner_is_admin(self, db_session: Session, project: Project, admin_user: User) -> None:
        # ``project`` fixture is owned by ``admin_user``.
        assert _builtin_role(db_session, project.id, _auth(admin_user)) == "admin"

    def test_member_viewer(self, db_session: Session, project: Project, normal_user: User) -> None:
        add_member(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="viewer",
        )
        db_session.commit()
        assert _builtin_role(db_session, project.id, _auth(normal_user)) == "viewer"

    def test_member_editor(self, db_session: Session, project: Project, normal_user: User) -> None:
        add_member(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="editor",
        )
        db_session.commit()
        assert _builtin_role(db_session, project.id, _auth(normal_user)) == "editor"

    def test_stranger_returns_none(self, db_session: Session, project: Project) -> None:
        stranger = _make_user(db_session, "stranger@test.local")
        assert _builtin_role(db_session, project.id, _auth(stranger)) is None

    def test_missing_project_returns_none(self, db_session: Session, normal_user: User) -> None:
        assert _builtin_role(db_session, uuid.uuid4(), _auth(normal_user)) is None

    def test_is_admin_kwarg_equivalent_to_authuser_flag(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        # Callers that pass a raw user_id string can set is_admin=True to
        # signal system-admin equivalence — same result as an AuthUser.
        assert (
            _builtin_role(
                db_session,
                project.id,
                str(normal_user.id),
                is_admin=True,
            )
            == "admin"
        )

    def test_ownership_beats_membership(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # Owner carries admin regardless of whether they also have a
        # (lower) membership row. Membership can never downgrade the
        # owner.
        add_member(
            db_session,
            project_id=project.id,
            user_id=admin_user.id,
            role="viewer",
        )
        db_session.commit()
        assert _builtin_role(db_session, project.id, _auth(admin_user)) == "admin"

    def test_garbage_user_id_returns_none(self, db_session: Session, project: Project) -> None:
        # A non-UUID string can't match any membership row.
        assert _builtin_role(db_session, project.id, "not-a-uuid") is None


class TestVerifyProjectCapability:
    """Ported from TestVerifyProjectRole when the ranking front door was deleted.

    Same behaviours, asked of the capability gate that replaced it: the
    404-on-deny anti-enumeration contract, sysadmin bypass, ownership alone
    granting admin authority, and an unknown capability being a programming
    error rather than a client error. Nothing else in the suite covered these
    for ``verify_project_capability``, so deleting the old class outright would
    have quietly dropped the coverage along with the function.

    The requirement is a capability now, so the read/write/govern grades stand
    in for the old viewer/editor/admin ladder: ``project.read`` is read grade,
    ``asset.write.content`` write, ``project.member.manage`` govern.
    """

    def test_viewer_passes_a_read_grade_requirement(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
        db_session.commit()
        authz = verify_project_capability(
            db_session, project.id, _auth(normal_user), "project.read"
        )
        assert authz.can("project.read")

    def test_viewer_fails_a_write_grade_requirement(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
        db_session.commit()
        with pytest.raises(HTTPException) as exc:
            verify_project_capability(
                db_session, project.id, _auth(normal_user), "asset.write.content"
            )
        assert exc.value.status_code == 404

    def test_editor_passes_a_write_grade_requirement(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        add_member(db_session, project_id=project.id, user_id=normal_user.id, role="editor")
        db_session.commit()
        authz = verify_project_capability(
            db_session, project.id, _auth(normal_user), "asset.write.content"
        )
        assert authz.can("asset.write.content")

    def test_editor_fails_a_govern_grade_requirement(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        add_member(db_session, project_id=project.id, user_id=normal_user.id, role="editor")
        db_session.commit()
        with pytest.raises(HTTPException) as exc:
            verify_project_capability(
                db_session, project.id, _auth(normal_user), "project.member.manage"
            )
        assert exc.value.status_code == 404

    def test_admin_passes_every_grade(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        add_member(db_session, project_id=project.id, user_id=normal_user.id, role="admin")
        db_session.commit()
        for capability in ("project.read", "asset.write.content", "project.member.manage"):
            authz = verify_project_capability(
                db_session, project.id, _auth(normal_user), capability
            )
            assert authz.can(capability)

    def test_stranger_404_for_any_capability(self, db_session: Session, project: Project) -> None:
        stranger = _make_user(db_session, "stranger2@test.local")
        for capability in ("project.read", "asset.write.content", "project.member.manage"):
            with pytest.raises(HTTPException) as exc:
                verify_project_capability(db_session, project.id, _auth(stranger), capability)
            assert exc.value.status_code == 404

    def test_missing_project_is_404(self, db_session: Session, normal_user: User) -> None:
        with pytest.raises(HTTPException) as exc:
            verify_project_capability(db_session, uuid.uuid4(), _auth(normal_user), "project.read")
        assert exc.value.status_code == 404

    def test_sysadmin_bypasses_every_capability(
        self, db_session: Session, project: Project
    ) -> None:
        sysadmin = _make_user(db_session, "sys2@test.local", is_admin=True)
        authz = verify_project_capability(
            db_session, project.id, _auth(sysadmin), "project.member.manage"
        )
        assert authz.can("project.member.manage")

    def test_owner_passes_a_govern_requirement(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # ``admin_user`` owns the project fixture but is not a sysadmin in the
        # row; ownership alone should grant governing authority.
        owner_no_sysadmin = AuthUser(
            user_id=str(admin_user.id),
            email=admin_user.email,
            display_name=admin_user.display_name or admin_user.email,
            is_admin=False,
        )
        authz = verify_project_capability(
            db_session, project.id, owner_no_sysadmin, "project.member.manage"
        )
        assert authz.can("project.member.manage")

    def test_unknown_capability_raises_value_error(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        """A gate naming a capability the catalog does not define is a bug.

        It must surface as a programming error rather than failing closed and
        reading as a permissions problem, which is the same reason the ranking
        front door raised on an unknown role name.
        """
        with pytest.raises(ValueError):
            verify_project_capability(
                db_session, project.id, _auth(normal_user), "project.superadmin"
            )


class TestVerifyProjectAccess:
    def test_viewer_member_passes_project_access(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        add_member(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="viewer",
        )
        db_session.commit()

        assert verify_project_access(db_session, project.id, _auth(normal_user)).id == project.id

    def test_stranger_fails_project_access(self, db_session: Session, project: Project) -> None:
        stranger = _make_user(db_session, "project-access-stranger@test.local")
        with pytest.raises(HTTPException) as exc:
            verify_project_access(db_session, project.id, _auth(stranger))
        assert exc.value.status_code == 404
