"""Tenant confinement and grant rules shared by the API-key admin routes.

``tenant.credential.manage`` says a caller may administer keys, not whose. A
tenant administrator reaches only keys whose principal (user or service
account) belongs to their own tenant; a system admin keeps the cross-tenant
view. A key outside the caller's tenant answers 404, exactly like a missing
one, so key ids from another tenant cannot be probed.
"""

from __future__ import annotations

import uuid
from typing import Iterable

from fastapi import HTTPException, status
from sqlmodel import Session

from backend.api.deps import assert_row_tenant_visible
from backend.core.auth.base import AuthUser
from backend.core.auth.scopes import BRANCH_MERGE_SCOPE
from backend.models.access.api_keys import ApiKey
from backend.models.access.service_accounts import ServiceAccount
from backend.models.access.users import User, belongs_to
from backend.models.projects.projects import Project

KEY_NOT_FOUND = "api key not found"


def key_principal_tenant_id(session: Session, row: ApiKey) -> uuid.UUID | None:
    """The tenant of the user or service account the key acts as."""

    if row.user_id is not None:
        owner = session.get(User, row.user_id)
        return row.tenant_id or (owner.tenant_id if owner is not None else None)
    account = session.get(ServiceAccount, row.service_account_id)
    return account.tenant_id if account is not None else None


def load_visible_key(session: Session, key_id: uuid.UUID) -> ApiKey:
    """Load a key the caller's tenant may administer, or 404."""

    row = session.get(ApiKey, key_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=KEY_NOT_FOUND)
    assert_row_tenant_visible(key_principal_tenant_id(session, row), detail=KEY_NOT_FOUND)
    return row


def require_visible_principal(
    session: Session,
    *,
    user_id: uuid.UUID | None,
    service_account_id: uuid.UUID | None,
) -> None:
    """A new key may only act as a principal of the caller's own tenant."""

    if service_account_id is not None:
        account = session.get(ServiceAccount, service_account_id)
        if account is None or account.deactivated_at is not None:
            raise HTTPException(status_code=404, detail="service account not found")
        assert_row_tenant_visible(account.tenant_id, detail="service account not found")
        return
    owner = session.get(User, user_id) if user_id is not None else None
    if owner is None:
        raise HTTPException(status_code=404, detail="user not found")
    from backend.core.middleware.tenant_context import get_tenant_id

    tenant = get_tenant_id()
    if tenant and not belongs_to(session, owner, tenant):
        raise HTTPException(status_code=404, detail="user not found")


def require_visible_projects(session: Session, project_ids: Iterable[uuid.UUID]) -> None:
    """A key's project allowlist may only name projects of the caller's tenant."""

    for project_id in project_ids:
        project = session.get(Project, project_id)
        detail = f"project not found: {project_id}"
        if project is None:
            raise HTTPException(status_code=404, detail=detail)
        assert_row_tenant_visible(project.tenant_id, detail=detail)


def require_interactive_merge_grant(
    user: AuthUser, *, before: Iterable[str], after: Iterable[str]
) -> None:
    """Only a person signed in to Lodge may grant sensitive scopes.

    Otherwise an agent holding an administrator's unrestricted key could grant
    itself the merge it was refused. Removing the grant is always allowed.
    """

    interactive_scopes = {BRANCH_MERGE_SCOPE, "manage:external-apps", "manage:app-domains"}
    granting = (set(after) - set(before)) & interactive_scopes
    if granting and user.granted_scopes is not None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"{', '.join(sorted(granting))} can only be granted by an administrator signed in "
                "to Lodge, not through an API key."
            ),
        )


__all__ = [
    "key_principal_tenant_id",
    "load_visible_key",
    "require_interactive_merge_grant",
    "require_visible_principal",
    "require_visible_projects",
]
