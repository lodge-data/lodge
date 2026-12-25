"""A change to one person, role or group withdraws only the grants of the people it reaches.

The principal-input trigger withdraws grants first and queues their refresh.
A users or role_definitions row names no principal column, and a group-level
row names a group, so the trigger used to withdraw every rule grant in the
project (for a tenant role or user, in every project of the tenant). Owners
and administrators then saw no governed records until the refresh finished.
"""

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.core.authz.capabilities import Capability
from backend.models.access.groups import Group, GroupMember, ProjectGroupMember
from backend.models.access.role_definitions import RoleDefinition
from backend.models.access.tenant_role_grants import TenantRoleGrant
from backend.models.access.users import User
from backend.models.projects.members import ProjectMember
from backend.modules.permissions.data_access.authority import Actor
from backend.modules.permissions.data_access.grants import refresh_principal
from backend.modules.permissions.data_access.key_resolver import KeyResolver
from backend.modules.permissions.data_access.rule_store import create_rule
from backend.modules.permissions.data_access.rules import (
    ConstantValues,
    GrantRule,
    GrantScope,
    PrincipalSelector,
)
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture


def _grant(session: Session, f: AccessFixture, name: str, selector: PrincipalSelector) -> None:
    create_rule(
        session,
        f.project,
        Actor(uuid.UUID(f.principal.principal_id), administrator=True),
        name=name,
        rule=GrantRule(
            selector=selector,
            scopes=(
                GrantScope(dimension_id=f.dimension, values=ConstantValues(values=("first",))),
            ),
        ),
    )


def _refresh(session: Session, f: AccessFixture, user: str) -> set[uuid.UUID]:
    refresh_principal(session, f.project, "user", user, [], KeyResolver(session, f.project))
    return _keys(session, f, user)


def _keys(session: Session, f: AccessFixture, user: str) -> set[uuid.UUID]:
    return set(
        session.scalars(
            text(
                "SELECT key_id FROM access_principal_grants WHERE project_id=:p "
                "AND principal_kind='user' AND principal_id=:u"
            ),
            {"p": f.project, "u": user},
        )
    )


def _user(session: Session, f: AccessFixture, label: str) -> User:
    user = User(
        tenant_id=f.tenant, email=f"{label}-{uuid.uuid4()}@example.test", display_name=label
    )
    session.add(user)
    session.flush()
    return user


def _role(session: Session, f: AccessFixture, label: str) -> RoleDefinition:
    role = RoleDefinition(
        tenant_id=f.tenant,
        project_id=f.project,
        key=f"{label.lower()}_{uuid.uuid4().hex}",
        name=label,
        capabilities=["project.read", "ontology.data.read"],
        grants_project_read=True,
    )
    session.add(role)
    session.flush()
    return role


def _member(session: Session, f: AccessFixture, role: RoleDefinition) -> str:
    member = _user(session, f, "member")
    session.add(
        ProjectMember(tenant_id=f.tenant, project_id=f.project, user_id=member.id, role_id=role.id)
    )
    session.flush()
    return str(member.id)


def _owner_with_manager_keys(session: Session, f: AccessFixture) -> str:
    """The owner holds the keys a project-managers rule gives, as on Ground Stop."""
    _grant(
        session,
        f,
        "Project managers see every center",
        PrincipalSelector(
            source="capability", required_capability=Capability.PROJECT_MEMBER_MANAGE
        ),
    )
    owner = f.principal.principal_id
    assert _refresh(session, f, owner) == {f.first}
    return owner


def test_another_users_status_change_keeps_the_owners_grants(owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        owner = _owner_with_manager_keys(session, f)
        colleague = _user(session, f, "colleague")

        session.execute(text("UPDATE users SET is_admin=true WHERE id=:u"), {"u": colleague.id})

        assert _keys(session, f, owner) == {f.first}


def test_a_users_own_deactivation_still_withdraws_their_grants_at_once(
    owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine) as session:
        owner = _owner_with_manager_keys(session, f)
        admin = _user(session, f, "administrator")
        session.execute(text("UPDATE users SET is_admin=true WHERE id=:u"), {"u": admin.id})
        assert _refresh(session, f, str(admin.id)) == {f.first}

        session.execute(text("UPDATE users SET is_active=false WHERE id=:u"), {"u": admin.id})

        assert _keys(session, f, str(admin.id)) == set()
        assert _keys(session, f, owner) == {f.first}


def test_a_role_change_withdraws_only_that_roles_holders(owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        owner = _owner_with_manager_keys(session, f)
        role = _role(session, f, "Northeast")
        member = _member(session, f, role)
        _grant(session, f, "Northeast sees", PrincipalSelector(source="role", selector_id=role.id))
        assert _refresh(session, f, member) == {f.first}

        session.execute(
            text("UPDATE role_definitions SET capabilities=CAST(:c AS jsonb) WHERE id=:r"),
            {"c": '["project.read"]', "r": role.id},
        )

        assert _keys(session, f, owner) == {f.first}
        assert _keys(session, f, member) == set(), "a holder's narrowing applies at once"
        assert _refresh(session, f, member) == {f.first}


def test_renaming_a_role_withdraws_nothing(owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        _owner_with_manager_keys(session, f)
        role = _role(session, f, "West")
        member = _member(session, f, role)
        _grant(session, f, "West sees", PrincipalSelector(source="role", selector_id=role.id))
        assert _refresh(session, f, member) == {f.first}

        session.execute(
            text("UPDATE role_definitions SET name='West Coast operations' WHERE id=:r"),
            {"r": role.id},
        )

        assert _keys(session, f, member) == {f.first}


def test_a_group_role_change_withdraws_only_the_groups_members(owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        owner = _owner_with_manager_keys(session, f)
        southeast, viewer = _role(session, f, "Southeast"), _role(session, f, "Viewer")
        group = Group(tenant_id=f.tenant, name=f"southeast-{uuid.uuid4().hex}")
        member = _user(session, f, "member")
        session.add(group)
        session.flush()
        session.add(GroupMember(tenant_id=f.tenant, group_id=group.id, user_id=member.id))
        link = ProjectGroupMember(
            tenant_id=f.tenant, project_id=f.project, group_id=group.id, role_id=southeast.id
        )
        session.add(link)
        session.flush()
        _grant(
            session, f, "Southeast sees", PrincipalSelector(source="role", selector_id=southeast.id)
        )
        assert _refresh(session, f, str(member.id)) == {f.first}

        session.execute(
            text("UPDATE project_group_members SET role_id=:r WHERE id=:id"),
            {"r": viewer.id, "id": link.id},
        )

        assert _keys(session, f, owner) == {f.first}
        assert _keys(session, f, str(member.id)) == set()


def test_a_tenant_role_change_withdraws_only_its_holders_through_groups(
    owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine) as session:
        owner = _owner_with_manager_keys(session, f)
        northeast = _role(session, f, "Northeast")
        member = _member(session, f, northeast)
        _grant(
            session, f, "Northeast sees", PrincipalSelector(source="role", selector_id=northeast.id)
        )
        assert _refresh(session, f, member) == {f.first}
        tenant_role = RoleDefinition(
            tenant_id=f.tenant,
            key=f"analyst_{uuid.uuid4().hex}",
            name="Analyst",
            capabilities=["project.read"],
        )
        group = Group(tenant_id=f.tenant, name=f"analysts-{uuid.uuid4().hex}")
        session.add_all([tenant_role, group])
        session.flush()
        session.add(GroupMember(tenant_id=f.tenant, group_id=group.id, user_id=uuid.UUID(member)))
        session.add(TenantRoleGrant(tenant_id=f.tenant, group_id=group.id, role_id=tenant_role.id))
        session.flush()

        session.execute(
            text("UPDATE role_definitions SET capabilities=CAST(:c AS jsonb) WHERE id=:r"),
            {"c": '["project.read", "ontology.data.read"]', "r": tenant_role.id},
        )

        assert _keys(session, f, owner) == {f.first}
        assert _keys(session, f, member) == set()


def test_deleting_a_role_nobody_holds_withdraws_nothing(owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        owner = _owner_with_manager_keys(session, f)
        unused = _role(session, f, "Unused")

        session.execute(text("DELETE FROM role_definitions WHERE id=:r"), {"r": unused.id})

        assert _keys(session, f, owner) == {f.first}
