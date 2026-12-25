"""An organization's administrator deletes their own self-serve organization.

``GET`` tells the danger zone on Billing & Usage the exact name to type and
whether the organization can delete itself. ``POST`` deletes it
(``backend.modules.tenants.self_delete``) and signs the caller out.

Both act only on the caller's own organization and admit only a person
signed in as an administrator of it: never a deployment administrator acting
on another organization, a service account, an API key, an OAuth client, or
someone viewing as another person.
"""

from __future__ import annotations

import uuid
from dataclasses import asdict

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel

from backend.api.auth.dependencies import _clear_auth_cookies
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.billing import stripe_errors
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.models.tenants.tenants import Tenant
from backend.modules.tenants.self_delete import (
    ConfirmationMismatch,
    OrganizationDeletionRefused,
    deletion_check,
    request_deletion,
)

router = APIRouter(prefix="/billing", tags=["billing"])

PERSON_ONLY = "Only an administrator signed in to this organization can delete it."


class OrganizationDeletionRead(BaseModel):
    #: The name the administrator types to confirm, exactly.
    name: str
    #: None when the organization can delete itself; otherwise why it cannot.
    refusal: str | None
    #: Member accounts the deletion removes.
    member_count: int


class OrganizationDeletionRequest(BaseModel):
    #: The organization's name, typed by the administrator.
    confirmation: str


def _own_organization(user: AuthUser) -> uuid.UUID:
    """The caller's home organization, when the caller is a person acting as themselves."""
    if (
        user.principal_kind != "user"
        or user.tenant_id is None
        or user.api_key_id is not None
        or user.granted_scopes is not None
        or user.granted_project_ids is not None
        or user.view_as_user_id is not None
        or user.view_as_role_id is not None
        or user.view_as_group_ids
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, PERSON_ONLY)
    return user.tenant_id


@router.get("/self/delete-organization", response_model=OrganizationDeletionRead)
def get_organization_deletion(
    user: AuthUser = Depends(require_tenant_capability("tenant.administer")),
) -> OrganizationDeletionRead:
    """The organization's name, member count, and whether it can delete itself."""
    tenant_id = _own_organization(user)
    with get_session() as session:
        tenant = session.get(Tenant, tenant_id)
        if tenant is None or tenant.status == "deleted":
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Organization not found")
        check = deletion_check(session, tenant)
    return OrganizationDeletionRead(**asdict(check))


@router.post("/self/delete-organization", status_code=status.HTTP_204_NO_CONTENT)
def delete_own_organization(
    body: OrganizationDeletionRequest,
    request: Request,
    response: Response,
    user: AuthUser = Depends(require_tenant_capability("tenant.administer")),
) -> None:
    """Delete the caller's organization and everything in it, then sign the caller out.

    Billing ends, the usage owed so far is charged, and every member loses
    access at once; the stored files and data are removed by the purge that
    follows within minutes.
    """
    from backend.core.ops.audit_streaming import enqueue_delivery

    tenant_id = _own_organization(user)
    with get_session() as session:
        try:
            with stripe_errors():
                event_ids = request_deletion(
                    session, tenant_id, actor=user, confirmation=body.confirmation
                )
        except ConfirmationMismatch as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
        except OrganizationDeletionRefused as exc:
            raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
        session.commit()
        for event_id in event_ids:
            enqueue_delivery(event_id, session)
    _clear_auth_cookies(response, request)
