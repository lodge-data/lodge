"""Precedence and parity for the project authorization resolver."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.authz.capabilities import Capability
from backend.core.authz.memo import authz_memo_scope, invalidate_project_authz
from backend.core.authz.resolver import has_capability, resolve_project_authz
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.groups import Group, GroupMember, ProjectGroupMember
from backend.models.access.users import User
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.support.tenants import add_tenant

TENANT = uuid.UUID("11111111-1111-1111-1111-111111111111")
OTHER_TENANT = uuid.UUID("22222222-2222-2222-2222-222222222222")


@pytest.fixture(autouse=True)
def organizations(db_session: Session) -> None:
    """Both organizations exist, as every person's organization does."""
    add_tenant(db_session, tenant_id=TENANT)
    add_tenant(db_session, tenant_id=OTHER_TENANT)


def _user(
    session: Session,
    email: str,
    *,
    tenant_id: uuid.UUID | None = TENANT,
    is_admin: bool = False,
) -> User:
    row = User(
        email=email,
        display_name=email.split("@")[0],
        hashed_password="x",
        tenant_id=tenant_id,
        is_admin=is_admin,
    )
    session.add(row)
    session.flush()
    return row


def _project(session: Session, owner: User, *, tenant_id: uuid.UUID | None = TENANT) -> Project:
    row = Project(
        name=f"P{uuid.uuid4().hex[:6]}", description="", owner_id=owner.id, tenant_id=tenant_id
    )
    session.add(row)
    session.flush()
    return row


def _auth(user: User, **kwargs: object) -> AuthUser:
    return AuthUser(
        user_id=str(user.id),
        email=user.email,
        display_name=user.display_name,
        is_admin=user.is_admin,
        tenant_id=user.tenant_id,
        **kwargs,  # type: ignore[arg-type]
    )


def _member(session: Session, project: Project, user: User, role: str) -> None:
    """Add a membership the way ``add_member`` does; the model stamps the project's tenant."""
    session.add(
        ProjectMember(
            project_id=project.id,
            user_id=user.id,
            role_id=role_id_for_key(session, key=role, tenant_id=None),
        )
    )
    session.flush()


def test_owner_holds_every_project_capability(db_session: Session) -> None:
    owner = _user(db_session, f"owner-{uuid.uuid4().hex[:8]}@acme.test")
    project = _project(db_session, owner)
    authz = resolve_project_authz(db_session, project.id, _auth(owner))
    assert authz is not None
    assert authz.source == "owner"
    assert authz.public_label == "admin"
    assert authz.can(Capability.PROJECT_MEMBER_MANAGE)


def test_non_member_has_no_access(db_session: Session) -> None:
    owner = _user(db_session, f"owner2-{uuid.uuid4().hex[:8]}@acme.test")
    outsider = _user(db_session, f"outsider-{uuid.uuid4().hex[:8]}@acme.test")
    project = _project(db_session, owner)
    assert resolve_project_authz(db_session, project.id, _auth(outsider)) is None


def test_viewer_reads_but_cannot_manage(db_session: Session) -> None:
    owner = _user(db_session, f"owner3-{uuid.uuid4().hex[:8]}@acme.test")
    viewer = _user(db_session, f"viewer-{uuid.uuid4().hex[:8]}@acme.test")
    project = _project(db_session, owner)
    _member(db_session, project, viewer, "viewer")

    authz = resolve_project_authz(db_session, project.id, _auth(viewer))
    assert authz is not None
    assert authz.source == "direct"
    assert authz.public_label == "member"
    assert authz.can(Capability.PROJECT_READ)
    assert not authz.can(Capability.PROJECT_MEMBER_MANAGE)
    assert not authz.can(Capability.ASSET_WRITE_CONTENT)


def test_direct_and_group_grants_combine_by_union(db_session: Session) -> None:
    owner = _user(db_session, f"owner4-{uuid.uuid4().hex[:8]}@acme.test")
    member = _user(db_session, f"both-{uuid.uuid4().hex[:8]}@acme.test")
    project = _project(db_session, owner)
    _member(db_session, project, member, "viewer")

    group = Group(name=f"G{uuid.uuid4().hex[:6]}", description="", tenant_id=TENANT)
    db_session.add(group)
    db_session.flush()
    db_session.add(GroupMember(group_id=group.id, user_id=member.id))
    db_session.add(
        ProjectGroupMember(
            project_id=project.id,
            group_id=group.id,
            role_id=role_id_for_key(db_session, key="editor", tenant_id=None),
        )
    )
    db_session.flush()

    authz = resolve_project_authz(db_session, project.id, _auth(member))
    assert authz is not None
    assert authz.source == "mixed"
    # Union, not "one wins": the editor grant contributes write on top of read.
    assert authz.can(Capability.ASSET_WRITE_CONTENT)
    assert authz.can(Capability.PROJECT_READ)
    assert not authz.can(Capability.PROJECT_MEMBER_MANAGE)


def test_any_admin_principal_still_holds_every_project_capability(
    db_session: Session,
) -> None:
    """Preserved behavior, deliberately.

    Narrowing this to ``is_system_admin_request`` so a tenant-scoped admin needs a
    tenant role grant is the intended end state, but it cannot ship until the
    writers of ``users.is_admin`` maintain that grant: otherwise a newly
    provisioned tenant admin is locked out of their own projects, and a demoted one
    keeps access indefinitely. This test exists so that change is a deliberate,
    visible edit rather than an accident.
    """
    owner = _user(db_session, f"owner5-{uuid.uuid4().hex[:8]}@acme.test")
    project = _project(db_session, owner)
    tenant_admin = _user(db_session, f"tadmin-{uuid.uuid4().hex[:8]}@acme.test", is_admin=True)

    with tenant_scope(TENANT):
        authz = resolve_project_authz(db_session, project.id, _auth(tenant_admin))
    assert authz is not None
    assert authz.source == "system_admin"
    assert authz.can(Capability.PROJECT_MEMBER_MANAGE)


def test_system_operator_holds_everything_everywhere(db_session: Session) -> None:
    owner = _user(db_session, f"owner6-{uuid.uuid4().hex[:8]}@acme.test")
    project = _project(db_session, owner)
    operator = _user(
        db_session, f"sysop-{uuid.uuid4().hex[:8]}@lodge.test", tenant_id=None, is_admin=True
    )

    authz = resolve_project_authz(db_session, project.id, _auth(operator))
    assert authz is not None
    assert authz.source == "system_admin"
    assert authz.can(Capability.PROJECT_MEMBER_MANAGE)


def test_project_scoped_api_key_cannot_widen_through_an_admin_user_row(
    db_session: Session,
) -> None:
    """The allowlist is checked before the admin short-circuit on purpose."""
    owner = _user(db_session, f"owner7-{uuid.uuid4().hex[:8]}@acme.test")
    reachable = _project(db_session, owner)
    unreachable = _project(db_session, owner)
    operator = _user(
        db_session, f"keyop-{uuid.uuid4().hex[:8]}@lodge.test", tenant_id=None, is_admin=True
    )

    scoped = _auth(operator, granted_project_ids=[reachable.id])
    assert resolve_project_authz(db_session, reachable.id, scoped) is not None
    assert resolve_project_authz(db_session, unreachable.id, scoped) is None


def test_a_frozen_key_reaches_nothing(db_session: Session) -> None:
    owner = _user(db_session, f"owner8-{uuid.uuid4().hex[:8]}@acme.test")
    project = _project(db_session, owner)
    frozen = _auth(owner, granted_project_ids=[])
    assert resolve_project_authz(db_session, project.id, frozen) is None


def test_bare_user_id_callers_still_resolve(db_session: Session) -> None:
    """The legacy call shape passes a raw id and an explicit is_admin flag."""
    owner = _user(db_session, f"owner9-{uuid.uuid4().hex[:8]}@acme.test")
    project = _project(db_session, owner)
    assert resolve_project_authz(db_session, project.id, owner.id) is not None
    assert has_capability(
        db_session, project.id, uuid.uuid4(), Capability.PROJECT_READ, is_admin=True
    )


def test_memoized_decision_is_dropped_when_a_grant_changes(db_session: Session) -> None:
    """Caching denials and grants is only safe because every mutation clears."""
    owner = _user(db_session, f"owner12-{uuid.uuid4().hex[:8]}@acme.test")
    member = _user(db_session, f"m12-{uuid.uuid4().hex[:8]}@acme.test")
    project = _project(db_session, owner)

    with authz_memo_scope():
        assert resolve_project_authz(db_session, project.id, _auth(member)) is None
        _member(db_session, project, member, "viewer")
        # The row exists but the denial is still cached until something clears it,
        # which is exactly why the mutators call invalidate_project_authz.
        assert resolve_project_authz(db_session, project.id, _auth(member)) is None
        invalidate_project_authz()
        assert resolve_project_authz(db_session, project.id, _auth(member)) is not None


def test_no_caching_outside_a_scope(db_session: Session) -> None:
    owner = _user(db_session, f"owner13-{uuid.uuid4().hex[:8]}@acme.test")
    member = _user(db_session, f"m13-{uuid.uuid4().hex[:8]}@acme.test")
    project = _project(db_session, owner)

    assert resolve_project_authz(db_session, project.id, _auth(member)) is None
    _member(db_session, project, member, "viewer")
    assert resolve_project_authz(db_session, project.id, _auth(member)) is not None, (
        "with no scope active nothing is cached, so a fresh read must see the grant"
    )


def test_a_user_row_resolves_like_the_user(db_session: Session) -> None:
    # Operation execution looks the executor up as a ``User`` row. It used to be
    # stringified and parsed as an id, so every non-admin executor resolved as
    # nobody and could not run a function that reads a graph snapshot.
    owner = _user(db_session, f"owner-{uuid.uuid4().hex[:8]}@acme.test")
    member = _user(db_session, f"member-{uuid.uuid4().hex[:8]}@acme.test")
    project = _project(db_session, owner)
    _member(db_session, project, member, "viewer")

    authz = resolve_project_authz(db_session, project.id, member)

    assert authz is not None
    assert authz.can(Capability.PROJECT_READ)
    assert authz == resolve_project_authz(db_session, project.id, _auth(member))


def test_a_user_row_from_another_tenant_has_no_access(db_session: Session) -> None:
    owner = _user(db_session, f"owner-{uuid.uuid4().hex[:8]}@acme.test")
    outsider = _user(db_session, f"out-{uuid.uuid4().hex[:8]}@other.test", tenant_id=OTHER_TENANT)
    project = _project(db_session, owner)

    assert resolve_project_authz(db_session, project.id, outsider) is None


def test_no_principal_has_no_access(db_session: Session) -> None:
    owner = _user(db_session, f"owner-{uuid.uuid4().hex[:8]}@acme.test")
    project = _project(db_session, owner)

    assert resolve_project_authz(db_session, project.id, None) is None


def test_an_unrecognized_principal_is_a_caller_bug(db_session: Session) -> None:
    owner = _user(db_session, f"owner-{uuid.uuid4().hex[:8]}@acme.test")
    project = _project(db_session, owner)

    with pytest.raises(TypeError, match="AuthUser, a User row, or a user id"):
        resolve_project_authz(db_session, project.id, object())
