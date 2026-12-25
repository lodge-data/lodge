"""A connection's owner and actor resolve project access from their real user row.

Resolved against the real authorization resolver, not a patched gate: the bug
this pins was a bare owner id resolving a system administrator as a non-admin,
so a pipeline in a project they reach without a membership row was refused.

Tenancy and ``is_admin``: ``resolve_project_authz`` compares the principal's
home tenant with the project's tenant before the admin short-circuit. An admin
whose ``users.tenant_id`` names another tenant is refused; an admin with no home
tenant (a platform administrator) is not tenant-scoped; a legacy project with no
tenant is visible to every tenant.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException
from sqlmodel import Session

from backend.core.auth.project_access import stored_user_principal, verify_project_access
from backend.core.connectors.security.accounts import load_connector_credentials
from backend.core.connectors.security.crypto import encrypt_credentials
from backend.models.access.users import User
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID

pytestmark = pytest.mark.integration

TOKEN = {"personal_access_token": "owner-token"}


def _user(
    session: Session,
    *,
    is_admin: bool,
    tenant_id: uuid.UUID | None = DEFAULT_TEST_TENANT_ID,
    is_active: bool = True,
) -> User:
    user = User(
        email=f"{uuid.uuid4().hex}@example.test",
        display_name="Person",
        is_admin=is_admin,
        is_active=is_active,
        tenant_id=tenant_id,
    )
    session.add(user)
    session.commit()
    return user


@pytest.fixture
def project(db_session: Session) -> Project:
    """A project owned by somebody else, so nobody below reaches it as its owner."""
    creator = _user(db_session, is_admin=False)
    project = Project(name="Pipelines", tenant_id=DEFAULT_TEST_TENANT_ID, owner_id=creator.id)
    db_session.add(project)
    db_session.commit()
    return project


def _connection(
    session: Session, project: Project, owner: User, *, audience: str = "personal"
) -> ConnectorConfig:
    account = ConnectorAccount(
        tenant_id=project.tenant_id,
        owner_user_id=owner.id,
        connector_type="github",
        display_name="Repository",
        audience=audience,
        project_ids=[str(project.id)] if audience == "projects" else [],
        credentials_encrypted=encrypt_credentials(TOKEN),
        resource_config={"repos": ["acme/one"]},
    )
    session.add(account)
    session.commit()
    binding = ConnectorConfig(
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="github",
        display_name="Repository",
        account_id=account.id,
        config_json={"repos": ["acme/one"]},
        credentials_encrypted=encrypt_credentials({"__lodge_account_id": str(account.id)}),
    )
    session.add(binding)
    session.commit()
    return binding


def test_system_admin_owner_without_membership_uses_their_login(db_session, project):
    owner = _user(db_session, is_admin=True)
    binding = _connection(db_session, project, owner)

    released = load_connector_credentials(db_session, binding, actor_id=owner.id)

    assert released["personal_access_token"] == "owner-token"


def test_scheduled_run_for_a_system_admin_owner_uses_their_login(db_session, project):
    owner = _user(db_session, is_admin=True)
    binding = _connection(db_session, project, owner)

    released = load_connector_credentials(db_session, binding, actor_id=owner.id, background=True)

    assert released["personal_access_token"] == "owner-token"


def test_platform_admin_without_home_tenant_is_not_tenant_scoped(db_session, project):
    owner = _user(db_session, is_admin=True, tenant_id=None)
    binding = _connection(db_session, project, owner)

    released = load_connector_credentials(db_session, binding, actor_id=owner.id)

    assert released["personal_access_token"] == "owner-token"


def test_non_admin_owner_without_membership_is_refused(db_session, project):
    owner = _user(db_session, is_admin=False)
    binding = _connection(db_session, project, owner)

    with pytest.raises(HTTPException) as error:
        load_connector_credentials(db_session, binding, actor_id=owner.id)

    assert error.value.status_code == 404


def test_deactivated_admin_owner_is_refused(db_session, project):
    owner = _user(db_session, is_admin=True)
    binding = _connection(db_session, project, owner)
    owner.is_active = False
    db_session.add(owner)
    db_session.commit()

    with pytest.raises(HTTPException) as error:
        load_connector_credentials(db_session, binding, actor_id=owner.id)

    assert error.value.status_code == 403


def test_admin_owner_from_another_tenant_is_refused(db_session, project):
    elsewhere = Tenant(name="Elsewhere", slug=f"elsewhere-{uuid.uuid4().hex[:8]}")
    db_session.add(elsewhere)
    db_session.commit()
    owner = _user(db_session, is_admin=True, tenant_id=elsewhere.id)
    binding = _connection(db_session, project, owner)

    with pytest.raises(HTTPException) as error:
        load_connector_credentials(db_session, binding, actor_id=owner.id)

    assert error.value.status_code == 404


def test_system_admin_actor_without_membership_uses_a_shared_login(db_session, project):
    owner = _user(db_session, is_admin=True)
    actor = _user(db_session, is_admin=True)
    binding = _connection(db_session, project, owner, audience="projects")

    released = load_connector_credentials(db_session, binding, actor_id=actor.id)

    assert released["__lodge_actor_id"] == str(actor.id)


@pytest.mark.parametrize("change", ["deactivated", "not_admin", "missing"])
def test_shared_login_actor_needs_their_own_live_access(db_session, project, change):
    owner = _user(db_session, is_admin=True)
    binding = _connection(db_session, project, owner, audience="projects")
    if change == "missing":
        actor_id = uuid.uuid4()
    else:
        actor = _user(
            db_session, is_admin=change == "deactivated", is_active=change != "deactivated"
        )
        actor_id = actor.id

    with pytest.raises(HTTPException) as error:
        load_connector_credentials(db_session, binding, actor_id=actor_id)

    assert error.value.status_code == 404


@pytest.mark.parametrize("user_id", ["not-a-uuid", uuid.uuid4()])
def test_stored_user_principal_refuses_unknown_ids(db_session, user_id):
    with pytest.raises(HTTPException) as error:
        stored_user_principal(db_session, user_id)

    assert error.value.status_code == 404


def test_stored_user_principal_refuses_a_deactivated_admin(db_session, project):
    admin = _user(db_session, is_admin=True, is_active=False)

    with pytest.raises(HTTPException) as error:
        stored_user_principal(db_session, admin.id)

    assert error.value.status_code == 404


def test_stored_user_principal_carries_the_real_admin_flag(db_session, project):
    admin = _user(db_session, is_admin=True)

    principal = stored_user_principal(db_session, str(admin.id))

    assert verify_project_access(db_session, project.id, principal).id == project.id
    with pytest.raises(HTTPException):
        verify_project_access(db_session, project.id, admin.id)
