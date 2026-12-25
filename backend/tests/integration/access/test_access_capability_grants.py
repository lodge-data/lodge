"""Explicit grants follow current authority without an implicit clearance."""

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.authz.capabilities import Capability
from backend.core.authz.memo import authz_memo_scope
from backend.core.authz.resolver import resolve_project_authz
from backend.models.access.role_definitions import RoleDefinition
from backend.models.access.tenant_role_grants import TenantRoleGrant
from backend.models.access.users import User
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.permissions.data_access.authority import Actor
from backend.modules.permissions.data_access.grants import refresh_principal
from backend.modules.permissions.data_access.key_resolver import KeyResolver
from backend.modules.permissions.data_access.principal_facts import (
    candidate_principals,
    principal_facts,
)
from backend.modules.permissions.data_access.rule_store import RuleError, create_rule
from backend.modules.permissions.data_access.rules import (
    ConstantValues,
    GrantRule,
    GrantScope,
    PrincipalSelector,
)
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.tenants import add_tenant


def _save(session, f, selector):
    create_rule(
        session,
        f.project,
        Actor(uuid.UUID(f.principal.principal_id), administrator=True),
        name=f"Explicit authority / {selector.source} / "
        f"{selector.selector_id or selector.principal_id or selector.required_capability}",
        rule=GrantRule(
            selector=selector,
            scopes=(
                GrantScope(dimension_id=f.dimension, values=ConstantValues(values=("first",))),
            ),
        ),
    )


def _refresh(session, f, recipient):
    refresh_principal(session, f.project, "user", recipient, [], KeyResolver(session, f.project))
    return _keys(session, f, recipient)


def _keys(session, f, recipient):
    return set(
        session.scalars(
            text(
                "SELECT key_id FROM access_principal_grants WHERE project_id=:p "
                "AND principal_kind='user' AND principal_id=:u"
            ),
            {"p": f.project, "u": recipient},
        )
    )


def test_direct_condition_reloads_owner_after_cached_authority(owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session, authz_memo_scope():
        recipient = f.principal.principal_id
        user = session.get(User, uuid.UUID(recipient))
        assert user is not None
        authority = resolve_project_authz(session, f.project, user)
        assert authority is not None and authority.can(Capability.ONTOLOGY_SUBJECT_SCOPE_BYPASS)
        _save(
            session,
            f,
            PrincipalSelector(
                source="direct",
                principal_kind="user",
                principal_id=recipient,
                required_capability=Capability.ONTOLOGY_SUBJECT_SCOPE_BYPASS,
            ),
        )
        assert _refresh(session, f, recipient) == {f.first}
        cached = resolve_project_authz(session, f.project, user)
        assert cached is not None and cached.source == "owner"
        replacement = User(
            tenant_id=f.tenant, email=f"owner-{uuid.uuid4()}@example.test", display_name="New owner"
        )
        session.add(replacement)
        session.flush()
        replacement_id = replacement.id
        session.execute(
            text("UPDATE projects SET owner_id=:owner WHERE id=:p"),
            {"owner": replacement_id, "p": f.project},
        )
        assert _keys(session, f, recipient) == set(), (
            "ownership withdrawal must revoke before a worker runs"
        )
        assert _refresh(session, f, recipient) == set()
        assert (
            session.scalar(text("SELECT owner_id FROM projects WHERE id=:p"), {"p": f.project})
            == replacement_id
        )
        assert _refresh(session, f, str(replacement_id)) == set(), (
            "new ownership alone supplies no explicit keys"
        )


def test_explicit_capability_rule_discovers_admin_and_revokes_after_demotion(
    owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine) as session, authz_memo_scope():
        administrator = User(
            tenant_id=f.tenant,
            email=f"admin-{uuid.uuid4()}@example.test",
            display_name="Administrator",
            is_admin=True,
        )
        session.add(administrator)
        session.flush()
        recipient = str(administrator.id)
        assert ("user", recipient) in candidate_principals(session, f.project)
        assert _refresh(session, f, recipient) == set(), "authority alone is not a clearance"
        _save(
            session,
            f,
            PrincipalSelector(
                source="capability", required_capability=Capability.ONTOLOGY_SENSITIVE_READ
            ),
        )
        assert _refresh(session, f, recipient) == {f.first}
        session.execute(
            text("UPDATE users SET is_admin=false WHERE id=:u"), {"u": administrator.id}
        )
        assert _keys(session, f, recipient) == set(), "demotion must revoke before a worker runs"
        assert _refresh(session, f, recipient) == set()


def test_only_platform_and_same_tenant_admins_are_candidates(owner_engine, access_fixture):
    """Another tenant's administrator never shows up among a project's people."""
    f = access_fixture
    with Session(owner_engine) as session:
        admins = {
            label: User(
                tenant_id=tenant,
                email=f"{label}-{uuid.uuid4()}@example.test",
                display_name=label,
                is_admin=True,
            )
            for label, tenant in (
                ("platform", None),
                ("same-tenant", f.tenant),
                ("other-tenant", add_tenant(session)),
            )
        }
        session.add_all(admins.values())
        session.flush()
        found = set(candidate_principals(session, f.project))
        assert ("user", str(admins["platform"].id)) in found
        assert ("user", str(admins["same-tenant"].id)) in found
        assert ("user", str(admins["other-tenant"].id)) not in found


def test_project_role_facts_exclude_tenant_only_roles(owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        user = User(
            tenant_id=f.tenant, email=f"member-{uuid.uuid4()}@example.test", display_name="Member"
        )
        tenant_role = RoleDefinition(
            tenant_id=f.tenant,
            scope="tenant",
            key=f"tenant_{uuid.uuid4().hex}",
            name="Tenant reader",
            capabilities=["project.read", "ontology.data.read"],
            grants_project_read=True,
        )
        project_role = RoleDefinition(
            tenant_id=f.tenant,
            project_id=f.project,
            key=f"project_{uuid.uuid4().hex}",
            name="Project reader",
            capabilities=["project.read", "ontology.data.read", "ontology.restricted.read"],
            grants_project_read=True,
        )
        session.add_all([user, tenant_role, project_role])
        session.flush()
        session.add(TenantRoleGrant(tenant_id=f.tenant, user_id=user.id, role_id=tenant_role.id))
        session.add(
            ProjectMember(
                tenant_id=f.tenant, project_id=f.project, user_id=user.id, role_id=project_role.id
            )
        )
        session.flush()
        facts = principal_facts(session, f.project, "user", str(user.id))
        assert facts.roles == {tenant_role.id, project_role.id}
        assert facts.project_roles == {project_role.id}
        assert Capability.ONTOLOGY_DATA_READ in facts.capabilities
        recipient = str(user.id)
        _save(
            session,
            f,
            PrincipalSelector(source="role", selector_id=tenant_role.id, role_scope="project"),
        )
        assert _refresh(session, f, recipient) == set(), (
            "a tenant-only role cannot satisfy a project membership rule"
        )
        _save(
            session,
            f,
            PrincipalSelector(
                source="role",
                selector_id=project_role.id,
                role_scope="project",
                required_capability=Capability.ONTOLOGY_RESTRICTED_READ,
            ),
        )
        assert _refresh(session, f, recipient) == {f.first}
        session.execute(
            text(
                "UPDATE role_definitions SET capabilities='[\"project.read\"]'::jsonb WHERE id=:r"
            ),
            {"r": project_role.id},
        )
        assert _keys(session, f, recipient) == set(), (
            "role permission withdrawal must revoke before a worker runs"
        )
        assert _refresh(session, f, recipient) == set(), (
            "cached role rows cannot retain a withdrawn permission"
        )


def test_role_selector_refuses_a_role_from_another_project(owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        other = Project(
            name="Other project", tenant_id=f.tenant, owner_id=uuid.UUID(f.principal.principal_id)
        )
        session.add(other)
        session.flush()
        role = RoleDefinition(
            tenant_id=f.tenant,
            project_id=other.id,
            key=f"other_{uuid.uuid4().hex}",
            name="Other project reviewer",
            capabilities=["project.read"],
            grants_project_read=True,
        )
        session.add(role)
        session.flush()
        with pytest.raises(RuleError, match="role named by this rule does not exist"):
            _save(session, f, PrincipalSelector(source="role", selector_id=role.id))
