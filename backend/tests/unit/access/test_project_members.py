"""Tests for the project_members model + membership helpers."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.members import PROJECT_ROLES, ProjectMember
from backend.models.projects.projects import Project
from backend.modules.permissions import (
    MemberRoleMismatchError,
    UnknownProjectRoleError,
    add_member,
    get_role,
    is_member,
    list_members,
    projects_for_user,
    remove_member,
    set_role,
)
from backend.modules.permissions.role_lookup import (
    UnknownRoleError,
    key_for_role_id,
    role_id_for_key,
)

pytestmark = pytest.mark.unit


def _make_user(db_session: Session, email: str) -> User:
    from backend.core.auth.local import hash_password

    user = User(
        id=uuid.uuid4(),
        email=email,
        display_name=email.split("@")[0],
        hashed_password=hash_password("pw"),
        is_admin=False,
        is_active=True,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


class TestAddMember:
    def test_creates_row(self, db_session: Session, project: Project, normal_user: User) -> None:
        row = add_member(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="viewer",
        )
        db_session.commit()
        assert row.project_id == project.id
        assert row.user_id == normal_user.id
        assert key_for_role_id(db_session, row.role_id) == "viewer"
        assert row.added_by is None

    def test_returns_existing_on_duplicate(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        a = add_member(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="viewer",
        )
        db_session.commit()
        b = add_member(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="viewer",
        )
        db_session.commit()
        assert a.id == b.id
        assert len(list_members(db_session, project.id)) == 1

    def test_duplicate_with_different_role_raises(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        add_member(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="viewer",
        )
        db_session.commit()
        with pytest.raises(MemberRoleMismatchError):
            add_member(
                db_session,
                project_id=project.id,
                user_id=normal_user.id,
                role="admin",
            )

    def test_records_added_by(
        self,
        db_session: Session,
        project: Project,
        normal_user: User,
        admin_user: User,
    ) -> None:
        row = add_member(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="editor",
            added_by=admin_user.id,
        )
        db_session.commit()
        assert row.added_by == admin_user.id

    def test_unknown_role_raises(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        with pytest.raises(UnknownProjectRoleError):
            add_member(
                db_session,
                project_id=project.id,
                user_id=normal_user.id,
                role="owner",
            )


class TestSetRole:
    def test_updates_existing(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        add_member(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="viewer",
        )
        db_session.commit()
        row = set_role(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="editor",
        )
        db_session.commit()
        assert row is not None
        assert key_for_role_id(db_session, row.role_id) == "editor"

    def test_returns_none_when_missing(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        assert (
            set_role(
                db_session,
                project_id=project.id,
                user_id=normal_user.id,
                role="editor",
            )
            is None
        )

    def test_same_role_is_noop(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        original = add_member(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="viewer",
        )
        db_session.commit()
        original_updated_at = original.updated_at
        row = set_role(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="viewer",
        )
        db_session.commit()
        assert row is not None
        assert row.updated_at == original_updated_at

    def test_unknown_role_raises(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        add_member(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="viewer",
        )
        db_session.commit()
        with pytest.raises(UnknownProjectRoleError):
            set_role(
                db_session,
                project_id=project.id,
                user_id=normal_user.id,
                role="superadmin",
            )


class TestRemoveMember:
    def test_removes_existing(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        add_member(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="editor",
        )
        db_session.commit()
        assert (
            remove_member(
                db_session,
                project_id=project.id,
                user_id=normal_user.id,
            )
            is True
        )
        db_session.commit()
        assert not is_member(db_session, project_id=project.id, user_id=normal_user.id)

    def test_returns_false_when_missing(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        assert (
            remove_member(
                db_session,
                project_id=project.id,
                user_id=normal_user.id,
            )
            is False
        )


class TestLookups:
    def test_get_role_present(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        add_member(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="admin",
        )
        db_session.commit()
        assert get_role(db_session, project_id=project.id, user_id=normal_user.id) == "admin"

    def test_get_role_missing(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        assert get_role(db_session, project_id=project.id, user_id=normal_user.id) is None

    def test_is_member_flags(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        assert not is_member(db_session, project_id=project.id, user_id=normal_user.id)
        add_member(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="viewer",
        )
        db_session.commit()
        assert is_member(db_session, project_id=project.id, user_id=normal_user.id)

    def test_list_members_stable_order(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        u1 = _make_user(db_session, "m1@test.local")
        u2 = _make_user(db_session, "m2@test.local")
        u3 = _make_user(db_session, "m3@test.local")
        add_member(
            db_session,
            project_id=project.id,
            user_id=u1.id,
            role="viewer",
        )
        add_member(
            db_session,
            project_id=project.id,
            user_id=u2.id,
            role="editor",
        )
        add_member(
            db_session,
            project_id=project.id,
            user_id=u3.id,
            role="admin",
        )
        db_session.commit()
        rows = list_members(db_session, project.id)
        # owner_id itself is NOT in project_members — only explicit grants show up.
        assert [r.user_id for r in rows] == [u1.id, u2.id, u3.id]

    def test_projects_for_user(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
        normal_user: User,
    ) -> None:
        other_project = Project(
            id=uuid.uuid4(),
            name="Other",
            description="",
            owner_id=admin_user.id,
        )
        db_session.add(other_project)
        db_session.commit()
        add_member(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="viewer",
        )
        add_member(
            db_session,
            project_id=other_project.id,
            user_id=normal_user.id,
            role="editor",
        )
        db_session.commit()
        rows = projects_for_user(db_session, normal_user.id)
        assert {r.project_id for r in rows} == {project.id, other_project.id}
        # Someone else's memberships are not returned.
        assert projects_for_user(db_session, admin_user.id) == []


class TestConstraints:
    def test_unique_project_user(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        db_session.add(
            ProjectMember(
                project_id=project.id,
                user_id=normal_user.id,
                role_id=role_id_for_key(db_session, key="viewer", tenant_id=None),
            )
        )
        db_session.commit()
        db_session.add(
            ProjectMember(
                project_id=project.id,
                user_id=normal_user.id,
                role_id=role_id_for_key(db_session, key="admin", tenant_id=None),
            )
        )
        with pytest.raises(IntegrityError):
            db_session.commit()
        db_session.rollback()

    def test_an_undefined_role_cannot_be_granted(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        """Was a CHECK on the role string; is now the service refusing the name.

        The three-value CHECK went with the string column -- it is exactly what a
        tenant-defined role has to be able to violate. The guarantee it provided
        did not disappear, it moved: a grant must point at a role row that exists,
        so naming one that does not is refused before any row is written.
        """
        with pytest.raises(UnknownRoleError):
            role_id_for_key(db_session, key="owner", tenant_id=None)

    def test_a_grant_cannot_point_at_a_nonexistent_role_row(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        """And the database refuses it too, if something bypasses the service."""
        db_session.add(
            ProjectMember(
                project_id=project.id,
                user_id=normal_user.id,
                role_id=uuid.uuid4(),
            )
        )
        with pytest.raises(IntegrityError):
            db_session.commit()
        db_session.rollback()

    def test_roles_constant_matches_check(self) -> None:
        # If someone adds a role to PROJECT_ROLES without updating the
        # migration's CHECK and the model's CheckConstraint, this test
        # still passes (the check is compile-time) — but the comment
        # serves as a reminder. Keep the three in sync.
        assert PROJECT_ROLES == ("viewer", "editor", "admin")
