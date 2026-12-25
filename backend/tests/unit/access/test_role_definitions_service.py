"""Role-definition and tenant-grant service behavior."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.core.auth.project_access import visible_project_ids
from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.authz.capabilities import KNOWN_CAPABILITIES, Capability, UnknownCapabilityError
from backend.core.authz.resolver import resolve_project_authz
from backend.models.access.groups import Group, GroupMember
from backend.models.access.tenant_role_grants import TenantRoleGrant
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.permissions import role_definitions as roles
from backend.modules.permissions import role_deletion, tenant_roles
from backend.tests.support.tenants import add_tenant

TENANT = uuid.UUID("11111111-1111-1111-1111-111111111111")
OTHER_TENANT = uuid.UUID("99999999-9999-9999-9999-999999999999")

# Most tests author roles as a fully privileged operator; the ceiling itself is
# covered by its own tests below.
ALL_CAPABILITIES = KNOWN_CAPABILITIES


@pytest.fixture(autouse=True)
def organizations(db_session: Session) -> None:
    """Both organizations exist, as every person's organization does."""
    add_tenant(db_session, tenant_id=TENANT)
    add_tenant(db_session, tenant_id=OTHER_TENANT)


def _user(session: Session, email: str, *, tenant_id: uuid.UUID | None = TENANT) -> User:
    row = User(
        email=email,
        display_name=email.split("@")[0],
        hashed_password="x",
        tenant_id=tenant_id,
    )
    session.add(row)
    session.flush()
    return row


def _project(session: Session, owner: User, name: str = "P") -> Project:
    row = Project(name=name, description="", owner_id=owner.id, tenant_id=TENANT)
    session.add(row)
    session.flush()
    return row


def test_seed_builtin_roles_is_idempotent(db_session: Session) -> None:
    first = roles.seed_builtin_roles(db_session, tenant_id=TENANT)
    second = roles.seed_builtin_roles(db_session, tenant_id=TENANT)
    assert {role.key for role in first} == {"viewer", "editor", "admin", "tenant_admin"}
    tenant_admin = next(role for role in first if role.key == "tenant_admin")
    assert tenant_admin.scope == "tenant"
    assert [role.id for role in first] == [role.id for role in second], (
        "re-seeding must return the same rows; a second set would make role "
        "resolution depend on which row a join picked"
    )


def test_builtin_capabilities_come_from_code_not_the_row(db_session: Session) -> None:
    roles.seed_builtin_roles(db_session, tenant_id=TENANT)
    admin = roles.get_builtin_role(db_session, "admin", tenant_id=TENANT)
    assert admin is not None
    assert admin.capabilities == [], "a built-in row must store no capabilities"
    assert roles.resolved_capabilities(admin) == BUILTIN_ROLE_CAPABILITIES["admin"]
    assert roles.to_read_model(admin).capabilities == sorted(BUILTIN_ROLE_CAPABILITIES["admin"])


def test_create_role_computes_both_derived_columns(db_session: Session) -> None:
    role = roles.create_role(
        db_session,
        tenant_id=TENANT,
        actor_capabilities=ALL_CAPABILITIES,
        key="case_reviewer",
        name="Case Reviewer",
        capabilities=[Capability.PROJECT_READ, Capability.ONTOLOGY_DATA_READ],
    )
    assert role.grants_project_read is True
    assert role.public_label == "member"

    governing = roles.create_role(
        db_session,
        tenant_id=TENANT,
        actor_capabilities=ALL_CAPABILITIES,
        key="engagement_admin",
        name="Engagement Admin",
        capabilities=[Capability.PROJECT_READ, Capability.PROJECT_MEMBER_MANAGE],
    )
    assert governing.public_label == "admin", (
        "holding project.member.manage is what 'admin' means to a user"
    )


def test_create_role_rejects_an_unknown_capability(db_session: Session) -> None:
    with pytest.raises(UnknownCapabilityError):
        roles.create_role(
            db_session,
            tenant_id=TENANT,
            actor_capabilities=ALL_CAPABILITIES,
            key="bogus",
            name="Bogus",
            capabilities=["project.read", "not.a.capability"],
        )


def test_update_role_recomputes_derived_columns(db_session: Session) -> None:
    role = roles.create_role(
        db_session,
        tenant_id=TENANT,
        actor_capabilities=ALL_CAPABILITIES,
        key="grower",
        name="Grower",
        capabilities=[Capability.PROJECT_READ],
    )
    assert role.public_label == "member"
    roles.update_role(
        db_session,
        role.id,
        tenant_id=TENANT,
        actor_capabilities=ALL_CAPABILITIES,
        capabilities=[Capability.PROJECT_READ, Capability.PROJECT_MEMBER_MANAGE],
    )
    assert role.public_label == "admin"
    assert role.grants_project_read is True


def test_builtin_roles_are_immutable_and_undeletable(db_session: Session) -> None:
    roles.seed_builtin_roles(db_session, tenant_id=TENANT)
    viewer = roles.get_builtin_role(db_session, "viewer", tenant_id=TENANT)
    assert viewer is not None
    with pytest.raises(roles.RoleNotAssignableError):
        roles.update_role(
            db_session,
            viewer.id,
            tenant_id=TENANT,
            actor_capabilities=ALL_CAPABILITIES,
            capabilities=[],
        )
    with pytest.raises(roles.RoleNotAssignableError):
        role_deletion.delete_role(db_session, viewer.id, tenant_id=TENANT)


def test_delete_role_refuses_while_grants_point_at_it(db_session: Session) -> None:
    user = _user(db_session, "grantee@acme.test")
    role = roles.create_role(
        db_session,
        tenant_id=TENANT,
        actor_capabilities=ALL_CAPABILITIES,
        key="temp",
        name="Temp",
        capabilities=[Capability.PROJECT_READ],
        scope="tenant",
    )
    tenant_roles.grant_tenant_role(
        db_session, tenant_id=TENANT, role_id=role.id, user_id=user.id, principal_kind="user"
    )
    with pytest.raises(roles.RoleInUseError) as excinfo:
        role_deletion.delete_role(db_session, role.id, tenant_id=TENANT)
    assert excinfo.value.grant_count == 1

    tenant_roles.revoke_tenant_role(db_session, tenant_id=TENANT, role_id=role.id, user_id=user.id)
    assert role_deletion.delete_role(db_session, role.id, tenant_id=TENANT) is True


def test_engagement_role_is_assignable_only_in_its_own_project(db_session: Session) -> None:
    owner = _user(db_session, "owner@acme.test")
    project = _project(db_session, owner, "Engagement")
    other = _project(db_session, owner, "Elsewhere")
    role = roles.create_role(
        db_session,
        tenant_id=TENANT,
        actor_capabilities=ALL_CAPABILITIES,
        key="reviewer",
        name="Reviewer",
        capabilities=[Capability.PROJECT_READ],
        project_id=project.id,
    )

    assert (
        roles.require_assignable_role(
            db_session, role.id, tenant_id=TENANT, project_id=project.id
        ).id
        == role.id
    )
    with pytest.raises(roles.RoleNotAssignableError):
        roles.require_assignable_role(db_session, role.id, tenant_id=TENANT, project_id=other.id)


def test_assignable_roles_includes_tenant_wide_plus_this_project(db_session: Session) -> None:
    owner = _user(db_session, "owner2@acme.test")
    project = _project(db_session, owner, "Scoped")
    roles.seed_builtin_roles(db_session, tenant_id=TENANT)
    roles.create_role(
        db_session,
        tenant_id=TENANT,
        actor_capabilities=ALL_CAPABILITIES,
        key="reviewer",
        name="Reviewer",
        capabilities=[Capability.PROJECT_READ],
        project_id=project.id,
    )
    keys_in_project = [
        r.key for r in roles.assignable_roles(db_session, tenant_id=TENANT, project_id=project.id)
    ]
    assert "reviewer" in keys_in_project
    assert keys_in_project[:3] == ["viewer", "editor", "admin"] or set(keys_in_project[:3]) == {
        "viewer",
        "editor",
        "admin",
    }, "built-ins sort first for the operator dropdown"

    keys_without_project = [
        r.key for r in roles.assignable_roles(db_session, tenant_id=TENANT, project_id=None)
    ]
    assert "reviewer" not in keys_without_project


def test_role_lookup_is_tenant_scoped(db_session: Session) -> None:
    role = roles.create_role(
        db_session,
        tenant_id=TENANT,
        actor_capabilities=ALL_CAPABILITIES,
        key="scoped",
        name="Scoped",
        capabilities=[Capability.PROJECT_READ],
    )
    assert roles.get_role(db_session, role.id, tenant_id=OTHER_TENANT) is None


def test_tenant_capabilities_union_direct_and_group_grants(db_session: Session) -> None:
    user = _user(db_session, "both@acme.test")
    group = Group(name="Analysts", description="", tenant_id=TENANT)
    db_session.add(group)
    db_session.flush()
    db_session.add(GroupMember(group_id=group.id, user_id=user.id))
    db_session.flush()

    read_role = roles.create_role(
        db_session,
        tenant_id=TENANT,
        actor_capabilities=ALL_CAPABILITIES,
        key="reader",
        name="Reader",
        capabilities=[Capability.PROJECT_READ],
        scope="tenant",
    )
    manage_role = roles.create_role(
        db_session,
        tenant_id=TENANT,
        actor_capabilities=ALL_CAPABILITIES,
        key="manager",
        name="Manager",
        capabilities=[Capability.PROJECT_MEMBER_MANAGE],
        scope="tenant",
    )
    tenant_roles.grant_tenant_role(
        db_session, tenant_id=TENANT, role_id=read_role.id, user_id=user.id, principal_kind="user"
    )
    tenant_roles.grant_tenant_role(
        db_session,
        tenant_id=TENANT,
        role_id=manage_role.id,
        group_id=group.id,
        principal_kind="user",
    )

    resolved = tenant_roles.resolve_tenant_capabilities(
        db_session, tenant_id=TENANT, user_id=user.id
    )
    assert resolved == {Capability.PROJECT_READ, Capability.PROJECT_MEMBER_MANAGE}, (
        "two roles combine by union, not by one winning"
    )


def test_service_accounts_cannot_hold_a_tenant_role(db_session: Session) -> None:
    user = _user(db_session, "svc@acme.test")
    role = roles.create_role(
        db_session,
        tenant_id=TENANT,
        actor_capabilities=ALL_CAPABILITIES,
        key="svc",
        name="Svc",
        capabilities=[Capability.PROJECT_READ],
        scope="tenant",
    )
    with pytest.raises(tenant_roles.TenantRolePrincipalError):
        tenant_roles.grant_tenant_role(
            db_session,
            tenant_id=TENANT,
            role_id=role.id,
            user_id=user.id,
            principal_kind="service_account",
        )
    assert (
        tenant_roles.resolve_tenant_capabilities(
            db_session, tenant_id=TENANT, user_id=user.id, principal_kind="service_account"
        )
        == frozenset()
    )


def test_tenant_grant_requires_exactly_one_principal(db_session: Session) -> None:
    role = roles.create_role(
        db_session,
        tenant_id=TENANT,
        actor_capabilities=ALL_CAPABILITIES,
        key="one",
        name="One",
        capabilities=[Capability.PROJECT_READ],
        scope="tenant",
    )
    with pytest.raises(tenant_roles.TenantRolePrincipalError):
        tenant_roles.grant_tenant_role(
            db_session, tenant_id=TENANT, role_id=role.id, principal_kind="user"
        )


def test_engagement_role_cannot_be_granted_tenant_wide(db_session: Session) -> None:
    owner = _user(db_session, "owner3@acme.test")
    project = _project(db_session, owner, "Only Here")
    user = _user(db_session, "member3@acme.test")
    role = roles.create_role(
        db_session,
        tenant_id=TENANT,
        actor_capabilities=ALL_CAPABILITIES,
        key="local",
        name="Local",
        capabilities=[Capability.PROJECT_READ],
        project_id=project.id,
    )
    with pytest.raises(tenant_roles.TenantRolePrincipalError):
        tenant_roles.grant_tenant_role(
            db_session, tenant_id=TENANT, role_id=role.id, user_id=user.id, principal_kind="user"
        )


def test_grant_is_idempotent(db_session: Session) -> None:
    user = _user(db_session, "idem@acme.test")
    role = roles.create_role(
        db_session,
        tenant_id=TENANT,
        actor_capabilities=ALL_CAPABILITIES,
        key="idem",
        name="Idem",
        capabilities=[Capability.PROJECT_READ],
        scope="tenant",
    )
    first = tenant_roles.grant_tenant_role(
        db_session, tenant_id=TENANT, role_id=role.id, user_id=user.id, principal_kind="user"
    )
    second = tenant_roles.grant_tenant_role(
        db_session, tenant_id=TENANT, role_id=role.id, user_id=user.id, principal_kind="user"
    )
    assert first.id == second.id


def test_tenant_role_project_capabilities_apply_to_resolution_and_listing(
    db_session: Session,
) -> None:
    owner = _user(db_session, "tenant-role-owner@acme.test")
    user = _user(db_session, "tenant-role-member@acme.test")
    project = _project(db_session, owner, "Tenant-wide project")
    role = roles.create_role(
        db_session,
        tenant_id=TENANT,
        actor_capabilities=ALL_CAPABILITIES,
        key="tenant_reviewer",
        name="Tenant reviewer",
        capabilities=[Capability.PROJECT_READ, Capability.ONTOLOGY_DATA_READ],
        scope="tenant",
    )
    tenant_roles.grant_tenant_role(
        db_session,
        tenant_id=TENANT,
        role_id=role.id,
        user_id=user.id,
        principal_kind="user",
    )
    db_session.flush()

    authz = resolve_project_authz(db_session, project.id, user.id)

    assert authz is not None
    assert Capability.ONTOLOGY_DATA_READ in authz.capabilities
    assert project.id in visible_project_ids(db_session, user.id, tenant_id=TENANT)


def test_provisioning_a_tenant_seeds_its_builtin_roles(db_session: Session) -> None:
    """A tenant with no roles could not have members at all, since every grant
    points at a role_definitions row."""
    from backend.modules.tenants.service import create_tenant

    tenant = create_tenant(db_session, name="Fresh Co", slug="fresh-co")
    seeded = {
        role.key
        for role in roles.assignable_roles(db_session, tenant_id=tenant.id, project_id=None)
    }
    assert seeded == {"viewer", "editor", "admin"}


def test_role_authoring_cannot_exceed_the_authors_own_capabilities(
    db_session: Session,
) -> None:
    """Without a ceiling, defining a role is a self-escalation primitive: author
    one holding every governing capability, grant it to yourself, done."""
    author_holds = frozenset({Capability.PROJECT_READ, Capability.ONTOLOGY_DATA_READ})

    with pytest.raises(roles.RoleCeilingError) as excinfo:
        roles.create_role(
            db_session,
            tenant_id=TENANT,
            actor_capabilities=author_holds,
            key="escalate",
            name="Escalate",
            capabilities=[Capability.PROJECT_READ, Capability.PROJECT_MEMBER_MANAGE],
        )
    assert excinfo.value.exceeded == frozenset({Capability.PROJECT_MEMBER_MANAGE})

    within = roles.create_role(
        db_session,
        tenant_id=TENANT,
        actor_capabilities=author_holds,
        key="within",
        name="Within",
        capabilities=[Capability.PROJECT_READ],
    )
    assert roles.resolved_capabilities(within) == {Capability.PROJECT_READ}


def test_update_role_cannot_widen_beyond_the_authors_capabilities(
    db_session: Session,
) -> None:
    role = roles.create_role(
        db_session,
        tenant_id=TENANT,
        actor_capabilities=ALL_CAPABILITIES,
        key="narrow",
        name="Narrow",
        capabilities=[Capability.PROJECT_READ],
    )
    with pytest.raises(roles.RoleCeilingError):
        roles.update_role(
            db_session,
            role.id,
            tenant_id=TENANT,
            actor_capabilities=frozenset({Capability.PROJECT_READ}),
            capabilities=[Capability.PROJECT_READ, Capability.ONTOLOGY_DATA_MERGE],
        )


def test_custom_role_cannot_reuse_a_builtin_key(db_session: Session) -> None:
    """A second role keyed 'admin' would shadow the built-in in every picker that
    keys on the name, and would break seed_builtin_roles' idempotency."""
    for key in ("viewer", "editor", "admin"):
        with pytest.raises(roles.RoleNotAssignableError):
            roles.create_role(
                db_session,
                tenant_id=TENANT,
                actor_capabilities=ALL_CAPABILITIES,
                key=key,
                name="Impostor",
                capabilities=[Capability.PROJECT_READ],
            )


def test_tenant_grant_refuses_a_custom_project_scoped_role(db_session: Session) -> None:
    """Granting a project-scoped role tenant-wide would apply it across the tenant
    with no membership row anywhere. Built-ins are the deliberate exception."""
    user = _user(db_session, "scopecheck@acme.test")
    role = roles.create_role(
        db_session,
        tenant_id=TENANT,
        actor_capabilities=ALL_CAPABILITIES,
        key="project_only",
        name="Project Only",
        capabilities=[Capability.PROJECT_READ],
        scope="project",
    )
    with pytest.raises(tenant_roles.TenantRolePrincipalError):
        tenant_roles.grant_tenant_role(
            db_session,
            tenant_id=TENANT,
            role_id=role.id,
            user_id=user.id,
            principal_kind="user",
        )

    builtin = roles.seed_builtin_roles(db_session, tenant_id=TENANT)
    admin = next(r for r in builtin if r.key == "admin")
    granted = tenant_roles.grant_tenant_role(
        db_session,
        tenant_id=TENANT,
        role_id=admin.id,
        user_id=user.id,
        principal_kind="user",
    )
    assert granted.role_id == admin.id


def test_tenant_grant_refuses_a_principal_from_another_tenant(db_session: Session) -> None:
    """Both FKs are global, so without an explicit check a tenant-A admin could
    hand A's capabilities to a tenant-B user, or to a B group whose every member
    would inherit them."""
    foreign_user = _user(db_session, "outsider@other.test", tenant_id=OTHER_TENANT)
    foreign_group = Group(name="Outsiders", description="", tenant_id=OTHER_TENANT)
    db_session.add(foreign_group)
    db_session.flush()

    role = roles.create_role(
        db_session,
        tenant_id=TENANT,
        actor_capabilities=ALL_CAPABILITIES,
        key="tenant_wide",
        name="Tenant Wide",
        capabilities=[Capability.PROJECT_READ],
        scope="tenant",
    )
    with pytest.raises(tenant_roles.TenantRolePrincipalError):
        tenant_roles.grant_tenant_role(
            db_session,
            tenant_id=TENANT,
            role_id=role.id,
            user_id=foreign_user.id,
            principal_kind="user",
        )
    with pytest.raises(tenant_roles.TenantRolePrincipalError):
        tenant_roles.grant_tenant_role(
            db_session,
            tenant_id=TENANT,
            role_id=role.id,
            group_id=foreign_group.id,
            principal_kind="user",
        )


def test_tenant_capability_resolution_never_crosses_tenants(db_session: Session) -> None:
    """The read path must carry the tenant predicate on the role and on group
    membership, not only on the grant row: a grant whose tenant_id was rewritten
    by the ambient stamp would otherwise leak another tenant's capabilities."""
    user = _user(db_session, "resolver@acme.test")
    foreign_role = roles.create_role(
        db_session,
        tenant_id=OTHER_TENANT,
        actor_capabilities=ALL_CAPABILITIES,
        key="foreign_power",
        name="Foreign Power",
        capabilities=[Capability.PROJECT_MEMBER_MANAGE],
        scope="tenant",
    )
    # Force the hostile shape directly: a grant row in TENANT pointing at a role
    # that belongs to OTHER_TENANT. The service refuses to create this, so the
    # row is inserted by hand to prove the read path also refuses to honour it.
    db_session.add(
        TenantRoleGrant(
            tenant_id=TENANT,
            user_id=user.id,
            role_id=foreign_role.id,
        )
    )
    db_session.flush()

    resolved = tenant_roles.resolve_tenant_capabilities(
        db_session, tenant_id=TENANT, user_id=user.id
    )
    assert resolved == frozenset(), (
        "a grant pointing at another tenant's role must contribute nothing"
    )


def test_group_inherited_capabilities_do_not_cross_tenants(db_session: Session) -> None:
    """A grant to a foreign group must contribute nothing, even to a user who is
    a member of it. The predicate is on the group rather than the membership row,
    because a group_members row can legitimately carry a NULL tenant."""
    user = _user(db_session, "crossgroup@acme.test")
    foreign_group = Group(name="Foreign", description="", tenant_id=OTHER_TENANT)
    db_session.add(foreign_group)
    db_session.flush()
    db_session.add(GroupMember(group_id=foreign_group.id, user_id=user.id))

    role = roles.create_role(
        db_session,
        tenant_id=TENANT,
        actor_capabilities=ALL_CAPABILITIES,
        key="group_power",
        name="Group Power",
        capabilities=[Capability.PROJECT_MEMBER_MANAGE],
        scope="tenant",
    )
    # Inserted directly: grant_tenant_role refuses this, and the point is that
    # the read path refuses to honour it too.
    db_session.add(TenantRoleGrant(tenant_id=TENANT, group_id=foreign_group.id, role_id=role.id))
    db_session.flush()

    assert (
        tenant_roles.resolve_tenant_capabilities(db_session, tenant_id=TENANT, user_id=user.id)
        == frozenset()
    )


def test_group_inherited_capabilities_survive_a_null_tenant_membership_row(
    db_session: Session,
) -> None:
    """Legacy group_members rows carry no tenant; inheritance must still work."""
    user = _user(db_session, "legacymember@acme.test")
    group = Group(name="Legacy Members", description="", tenant_id=TENANT)
    db_session.add(group)
    db_session.flush()
    db_session.add(GroupMember(group_id=group.id, user_id=user.id, tenant_id=None))
    db_session.flush()

    role = roles.create_role(
        db_session,
        tenant_id=TENANT,
        actor_capabilities=ALL_CAPABILITIES,
        key="legacy_group_role",
        name="Legacy Group Role",
        capabilities=[Capability.ONTOLOGY_DATA_READ],
        scope="tenant",
    )
    tenant_roles.grant_tenant_role(
        db_session,
        tenant_id=TENANT,
        role_id=role.id,
        group_id=group.id,
        principal_kind="user",
    )
    assert tenant_roles.resolve_tenant_capabilities(
        db_session, tenant_id=TENANT, user_id=user.id
    ) == {Capability.ONTOLOGY_DATA_READ}
