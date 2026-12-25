"""Tests for groups + group_members + project_group_members + the
effective_role integration that folds group grants into the
per-user resolution."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.authz.builtin_roles import strongest_builtin_role_within
from backend.core.authz.resolver import resolve_project_authz
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.permissions import (
    DuplicateGroupNameError,
    UnknownProjectRoleError,
    add_group_member,
    add_member,
    create_group,
    delete_group,
    grant_group_role,
    group_grants_for_user_on_project,
    groups_for_user,
    list_group_members,
    list_groups,
    list_project_group_grants,
    remove_group_member,
    revoke_group_role,
)
from backend.modules.permissions.role_lookup import key_for_role_id

pytestmark = pytest.mark.unit


def _builtin_role(session, project_id, user, **kwargs):
    """The strongest built-in role the caller's resolved grant amounts to."""
    authz = resolve_project_authz(session, project_id, user, **kwargs)
    return None if authz is None else strongest_builtin_role_within(authz.capabilities)


def _user(db_session: Session, email: str) -> User:
    from backend.core.auth.local import hash_password

    u = User(
        id=uuid.uuid4(),
        email=email,
        display_name=email.split("@")[0],
        hashed_password=hash_password("pw"),
        is_admin=False,
        is_active=True,
    )
    db_session.add(u)
    db_session.commit()
    db_session.refresh(u)
    return u


def _auth(user: User) -> AuthUser:
    return AuthUser(
        user_id=str(user.id),
        email=user.email,
        display_name=user.display_name or user.email,
        is_admin=user.is_admin,
    )


class TestGroupCRUD:
    def test_create(self, db_session: Session) -> None:
        g = create_group(db_session, name="Analysts")
        db_session.commit()
        assert g.name == "Analysts"
        assert g.id is not None

    def test_duplicate_name_rejected(self, db_session: Session) -> None:
        create_group(db_session, name="Dups")
        db_session.commit()
        with pytest.raises(DuplicateGroupNameError):
            create_group(db_session, name="Dups")

    def test_list(self, db_session: Session) -> None:
        create_group(db_session, name="G-A")
        create_group(db_session, name="G-B")
        db_session.commit()
        names = [g.name for g in list_groups(db_session)]
        assert "G-A" in names and "G-B" in names

    def test_delete_cascades_members(self, db_session: Session, normal_user: User) -> None:
        g = create_group(db_session, name="Deletable")
        db_session.commit()
        add_group_member(db_session, group_id=g.id, user_id=normal_user.id)
        db_session.commit()
        assert delete_group(db_session, g.id) is True
        db_session.commit()
        # Group gone → no membership rows → groups_for_user returns empty.
        assert groups_for_user(db_session, normal_user.id) == []


class TestGroupMembership:
    def test_add_idempotent(self, db_session: Session, normal_user: User) -> None:
        g = create_group(db_session, name="Idem")
        db_session.commit()
        r1 = add_group_member(db_session, group_id=g.id, user_id=normal_user.id)
        db_session.commit()
        r2 = add_group_member(db_session, group_id=g.id, user_id=normal_user.id)
        db_session.commit()
        assert r1.id == r2.id
        assert len(list_group_members(db_session, g.id)) == 1

    def test_remove(self, db_session: Session, normal_user: User) -> None:
        g = create_group(db_session, name="Removable")
        db_session.commit()
        add_group_member(db_session, group_id=g.id, user_id=normal_user.id)
        db_session.commit()
        assert remove_group_member(db_session, group_id=g.id, user_id=normal_user.id) is True
        db_session.commit()
        assert list_group_members(db_session, g.id) == []

    def test_groups_for_user(self, db_session: Session, normal_user: User) -> None:
        g1 = create_group(db_session, name="GU1")
        g2 = create_group(db_session, name="GU2")
        db_session.commit()
        add_group_member(db_session, group_id=g1.id, user_id=normal_user.id)
        add_group_member(db_session, group_id=g2.id, user_id=normal_user.id)
        db_session.commit()
        assert set(groups_for_user(db_session, normal_user.id)) == {g1.id, g2.id}


class TestProjectGroupGrants:
    def test_grant_and_list(self, db_session: Session, project: Project) -> None:
        g = create_group(db_session, name="Grant")
        db_session.commit()
        grant_group_role(db_session, project_id=project.id, group_id=g.id, role="editor")
        db_session.commit()
        grants = list_project_group_grants(db_session, project.id)
        assert len(grants) == 1
        assert key_for_role_id(db_session, grants[0].role_id) == "editor"

    def test_grant_update_in_place(self, db_session: Session, project: Project) -> None:
        g = create_group(db_session, name="Upd")
        db_session.commit()
        grant_group_role(db_session, project_id=project.id, group_id=g.id, role="viewer")
        db_session.commit()
        grant_group_role(db_session, project_id=project.id, group_id=g.id, role="admin")
        db_session.commit()
        grants = list_project_group_grants(db_session, project.id)
        assert len(grants) == 1
        assert key_for_role_id(db_session, grants[0].role_id) == "admin"

    def test_grant_unknown_role(self, db_session: Session, project: Project) -> None:
        g = create_group(db_session, name="Bad")
        db_session.commit()
        with pytest.raises(UnknownProjectRoleError):
            grant_group_role(
                db_session,
                project_id=project.id,
                group_id=g.id,
                role="king",
            )

    def test_revoke(self, db_session: Session, project: Project) -> None:
        g = create_group(db_session, name="Rev")
        db_session.commit()
        grant_group_role(db_session, project_id=project.id, group_id=g.id, role="viewer")
        db_session.commit()
        assert revoke_group_role(db_session, project_id=project.id, group_id=g.id) is True
        db_session.commit()
        assert list_project_group_grants(db_session, project.id) == []


class TestHighestGroupRole:
    def test_single_group_grant(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        g = create_group(db_session, name="H1")
        db_session.commit()
        add_group_member(db_session, group_id=g.id, user_id=normal_user.id)
        grant_group_role(db_session, project_id=project.id, group_id=g.id, role="editor")
        db_session.commit()
        assert (
            group_grants_for_user_on_project(
                db_session, project_id=project.id, user_id=normal_user.id
            ).strongest_role
            == "editor"
        )

    def test_multiple_groups_max_wins(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        g1 = create_group(db_session, name="H2a")
        g2 = create_group(db_session, name="H2b")
        db_session.commit()
        add_group_member(db_session, group_id=g1.id, user_id=normal_user.id)
        add_group_member(db_session, group_id=g2.id, user_id=normal_user.id)
        grant_group_role(db_session, project_id=project.id, group_id=g1.id, role="viewer")
        grant_group_role(db_session, project_id=project.id, group_id=g2.id, role="admin")
        db_session.commit()
        assert (
            group_grants_for_user_on_project(
                db_session, project_id=project.id, user_id=normal_user.id
            ).strongest_role
            == "admin"
        )

    def test_none_when_user_not_in_any_granted_group(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        g = create_group(db_session, name="H3")
        db_session.commit()
        # Grant exists but user isn't in the group.
        grant_group_role(db_session, project_id=project.id, group_id=g.id, role="editor")
        db_session.commit()
        assert (
            group_grants_for_user_on_project(
                db_session, project_id=project.id, user_id=normal_user.id
            ).strongest_role
            is None
        )


class TestEffectiveRoleWithGroups:
    def test_group_grant_alone(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        g = create_group(db_session, name="E1")
        db_session.commit()
        add_group_member(db_session, group_id=g.id, user_id=normal_user.id)
        grant_group_role(db_session, project_id=project.id, group_id=g.id, role="editor")
        db_session.commit()
        assert _builtin_role(db_session, project.id, _auth(normal_user)) == "editor"

    def test_direct_beats_lower_group(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        g = create_group(db_session, name="E2")
        db_session.commit()
        add_group_member(db_session, group_id=g.id, user_id=normal_user.id)
        grant_group_role(db_session, project_id=project.id, group_id=g.id, role="viewer")
        add_member(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="admin",
        )
        db_session.commit()
        assert _builtin_role(db_session, project.id, _auth(normal_user)) == "admin"

    def test_group_beats_lower_direct(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        g = create_group(db_session, name="E3")
        db_session.commit()
        add_group_member(db_session, group_id=g.id, user_id=normal_user.id)
        grant_group_role(db_session, project_id=project.id, group_id=g.id, role="admin")
        add_member(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="viewer",
        )
        db_session.commit()
        assert _builtin_role(db_session, project.id, _auth(normal_user)) == "admin"

    def test_owner_unchanged_by_group_grant(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # Owner holds a viewer-role group grant on their own project —
        # ownership still wins.
        g = create_group(db_session, name="E4")
        db_session.commit()
        add_group_member(db_session, group_id=g.id, user_id=admin_user.id)
        grant_group_role(db_session, project_id=project.id, group_id=g.id, role="viewer")
        db_session.commit()
        assert _builtin_role(db_session, project.id, _auth(admin_user)) == "admin"
