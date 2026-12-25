"""Do setup or service work as the signed-in person who does it in production."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from fastapi import FastAPI
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import (
    AccessPrincipal,
    principal_scope,
    set_request_principal,
)
from backend.core.middleware.tenant_context import (
    TenantContextMiddleware,
    set_current_tenant_id,
    tenant_scope,
)
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID


@contextmanager
def acting_as(user: User | uuid.UUID, tenant_id: uuid.UUID | None) -> Iterator[None]:
    """Run the block as ``user`` in ``tenant_id``, the scope a request gives them.

    ``db_session`` otherwise reads as the uncleared fixture reader, whose
    governed writes the database refuses and whose rows carry no tenant.
    """
    user_id = user if isinstance(user, uuid.UUID) else user.id
    with tenant_scope(tenant_id), principal_scope(AccessPrincipal("user", str(user_id))):
        yield


@pytest.fixture
def acting_admin(project: Project, admin_user: User) -> Iterator[None]:
    """The whole test acts as the project's admin."""
    with acting_as(admin_user, project.tenant_id):
        yield


def join_organization(session: Session, user: User, tenant_id: uuid.UUID | None) -> None:
    """Give ``user`` the organization membership a real account has."""
    user.tenant_id = tenant_id
    session.add(user)
    session.commit()


@pytest.fixture
def acting_member(db_session: Session, project: Project, normal_user: User) -> Iterator[None]:
    """The whole test acts as ``normal_user``, a person in the project's organization.

    The test still grants whatever project role it needs.
    """
    join_organization(db_session, normal_user, project.tenant_id)
    with acting_as(normal_user, project.tenant_id):
        yield


def sign_in(app: FastAPI, user: User) -> None:
    """Answer ``get_current_user`` with ``user`` in an app built from a few routers.

    Like the real dependency, it stamps the request with the person and their
    organization, which row-level security reads. A fixture user outside every
    organization works in the default one.
    """
    from backend.api.auth import get_current_user

    app.add_middleware(TenantContextMiddleware)

    async def current_user() -> AuthUser:
        tenant_id = user.tenant_id or DEFAULT_TEST_TENANT_ID
        set_request_principal("user", str(user.id), system_admin=user.is_admin)
        set_current_tenant_id(tenant_id)
        return AuthUser(
            user_id=str(user.id),
            email=user.email,
            display_name=user.display_name,
            is_admin=user.is_admin,
            tenant_id=tenant_id,
        )

    app.dependency_overrides[get_current_user] = current_user
