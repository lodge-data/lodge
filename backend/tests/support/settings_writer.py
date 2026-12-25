"""Build a non-admin user who holds tenant.settings.read/write through a tenant role."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.authz.capabilities import KNOWN_CAPABILITIES
from backend.models.access.users import User
from backend.models.tenants.tenants import Tenant
from backend.modules.permissions import role_definitions, tenant_roles


def make_settings_writer(
    session: Session, user: User, client: TestClient, tenant: Tenant
) -> TestClient:
    """Home ``user`` in ``tenant``, grant a settings read/write role, re-mint its token."""
    import backend.core.auth.tokens as tokens

    user.tenant_id = tenant.id
    session.add(user)
    role = role_definitions.create_role(
        session,
        tenant_id=tenant.id,
        key="settings_writer",
        name="Settings writer",
        scope="tenant",
        capabilities=["tenant.settings.read", "tenant.settings.write"],
        actor_capabilities=KNOWN_CAPABILITIES,
    )
    tenant_roles.grant_tenant_role(
        session,
        tenant_id=tenant.id,
        role_id=role.id,
        user_id=user.id,
        principal_kind="user",
    )
    session.commit()
    session.refresh(user)
    client.headers.update({"Authorization": f"Bearer {tokens.issue_token_pair(user).access_token}"})
    return client
