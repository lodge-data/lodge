"""Sacred contract: a direct member of a tenant project has access.

Memberships in a tenant project carry that tenant (the insert-time stamp
writes it). Member lookups that read
"no tenant given" as ``tenant_id IS NULL`` never found them: every non-owner,
non-admin member of a tenant project was added (201) and then got nothing --
an empty project list, 404 on the project, and a member list showing only the
owner. A membership's tenant is its project's tenant; these tests pin that the
resolver, the project listing, the member list, and duplicate detection all
read it that way, and that legacy NULL-tenant projects keep working.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.auth.project_access import visible_project_ids
from backend.core.authz.resolver import resolve_project_authz
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.permissions.members import (
    MemberRoleMismatchError,
    add_member,
    add_member_with_role_id,
    list_members,
    projects_for_user,
)
from backend.modules.permissions.role_definitions import create_role
from backend.modules.permissions.role_lookup import role_row_for_key

pytestmark = pytest.mark.contract


def _user(session: Session, tenant_id: uuid.UUID | None) -> User:
    row = User(
        email=f"{uuid.uuid4().hex}@member-tenant.test",
        display_name="Member",
        hashed_password="x",
        tenant_id=tenant_id,
    )
    session.add(row)
    session.flush()
    return row


def _project(session: Session, owner: User, tenant_id: uuid.UUID | None) -> Project:
    row = Project(name=f"P{uuid.uuid4().hex[:6]}", owner_id=owner.id, tenant_id=tenant_id)
    session.add(row)
    session.flush()
    return row


def _auth(user: User) -> AuthUser:
    return AuthUser(
        user_id=str(user.id),
        email=user.email,
        display_name=user.display_name,
        is_admin=False,
        tenant_id=user.tenant_id,
    )


def test_tenant_project_members_resolve_list_and_dedupe(
    db_session: Session, provisioned_tenant
) -> None:
    tenant_id = provisioned_tenant.id
    owner = _user(db_session, tenant_id)
    project = _project(db_session, owner, tenant_id)
    custom_member = _user(db_session, tenant_id)
    builtin_member = _user(db_session, tenant_id)
    custom_role = create_role(
        db_session,
        tenant_id=tenant_id,
        project_id=project.id,
        key="reviewer",
        name="Reviewer",
        capabilities=["project.read", "project.member.read"],
        actor_capabilities=frozenset({"project.read", "project.member.read"}),
    )
    editor = role_row_for_key(db_session, key="editor", tenant_id=tenant_id, project_id=project.id)

    # The API path: ambient tenant scope active, no tenant argument, so the
    # before_insert stamp fires on the membership rows.
    with tenant_scope(tenant_id):
        add_member_with_role_id(
            db_session, project_id=project.id, user_id=custom_member.id, role_id=custom_role.id
        )
        add_member(db_session, project_id=project.id, user_id=builtin_member.id, role="editor")

    listed = {row.user_id: row for row in list_members(db_session, project.id)}
    assert set(listed) == {custom_member.id, builtin_member.id}
    assert listed[custom_member.id].role_id == custom_role.id
    assert listed[builtin_member.id].role_id == editor.id
    assert all(row.tenant_id == tenant_id for row in listed.values())

    custom_authz = resolve_project_authz(db_session, project.id, _auth(custom_member))
    assert custom_authz is not None
    assert custom_authz.source == "direct"
    assert custom_authz.capabilities == frozenset({"project.read", "project.member.read"})
    builtin_authz = resolve_project_authz(db_session, project.id, _auth(builtin_member))
    assert builtin_authz is not None
    assert builtin_authz.can("project.read")

    for member in (custom_member, builtin_member):
        assert project.id in visible_project_ids(db_session, _auth(member))
        assert [row.project_id for row in projects_for_user(db_session, member.id)] == [project.id]

    with pytest.raises(MemberRoleMismatchError):
        add_member_with_role_id(
            db_session, project_id=project.id, user_id=custom_member.id, role_id=editor.id
        )
    with pytest.raises(MemberRoleMismatchError):
        add_member(db_session, project_id=project.id, user_id=builtin_member.id, role="viewer")


def test_membership_takes_project_tenant_not_ambient_or_missing_scope(
    db_session: Session, provisioned_tenant
) -> None:
    tenant_id = provisioned_tenant.id
    owner = _user(db_session, tenant_id)
    project = _project(db_session, owner, tenant_id)
    member = _user(db_session, tenant_id)
    raw_member = _user(db_session, tenant_id)

    # A background job with no ambient scope still writes the project's tenant.
    row = add_member(db_session, project_id=project.id, user_id=member.id, role="viewer")
    assert row.tenant_id == tenant_id
    assert resolve_project_authz(db_session, project.id, _auth(member)) is not None

    # A raw insert under some other ambient tenant is refused by row
    # security: that caller may not write another tenant's rows.
    role_id = role_row_for_key(db_session, key="viewer", tenant_id=tenant_id).id
    with tenant_scope(uuid.uuid4()):
        raw = ProjectMember(project_id=project.id, user_id=raw_member.id, role_id=role_id)
        with pytest.raises(DBAPIError, match="row-level security"):
            with db_session.begin_nested():
                db_session.add(raw)
                db_session.flush()

    # The same raw insert under the project's own tenant is stamped and lands.
    with tenant_scope(tenant_id):
        landed = ProjectMember(project_id=project.id, user_id=raw_member.id, role_id=role_id)
        db_session.add(landed)
        db_session.flush()
    assert landed.tenant_id == tenant_id
    assert resolve_project_authz(db_session, project.id, _auth(raw_member)) is not None


def test_null_tenant_project_members_still_resolve(db_session: Session) -> None:
    owner = _user(db_session, None)
    project = _project(db_session, owner, None)
    member = _user(db_session, None)

    row = add_member(db_session, project_id=project.id, user_id=member.id, role="viewer")
    assert row.tenant_id is None
    assert [r.user_id for r in list_members(db_session, project.id)] == [member.id]
    authz = resolve_project_authz(db_session, project.id, _auth(member))
    assert authz is not None and authz.can("project.read")
    assert project.id in visible_project_ids(db_session, _auth(member))
    with pytest.raises(MemberRoleMismatchError):
        add_member(db_session, project_id=project.id, user_id=member.id, role="editor")
