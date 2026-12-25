"""Tenant self-service Email delivery config.

Mirrors the auth boundary already used by ``tenant_config``:

* **Self-service** (``/admin/email-delivery``, ``require_admin``): a tenant admin
  reads and sets their OWN tenant's email-delivery config, resolved from the
  request's tenant context. No tenant id is accepted in the path -- a tenant
  admin can never address another tenant. This is what lets a design-partner
  workspace configure its own Resend/SMTP sending without a system admin.

The system-admin cross-tenant surface stays where it is (the tenant-secrets
routes + ``/admin/tenants/{id}/email/test-send``), so a system admin still
configures any tenant by id.

Only the curated email-delivery keys are writable here (Resend + SMTP). The
generic tenant-secrets store (BYO provider keys, etc.) remains system-admin
only; a tenant admin cannot set arbitrary secrets through this narrow surface.
Secret values are write-only: reads return presence + last-set metadata, never
plaintext.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlmodel import Session

from backend.api.auth.tenant_capabilities import (
    require_administrator,
    require_tenant_capability,
)
from backend.api.deps import get_session, parse_actor, require_tenant_context
from backend.core.auth.base import AuthUser
from backend.modules.communications.email_sender import (
    RESEND_API_KEY_SECRET,
    RESEND_FROM_ADDRESS_SECRET,
    RESEND_REPLY_TO_SECRET,
    EmailDeliveryError,
)
from backend.modules.communications.email_test_send import (
    EmailTestConfigError,
    TestSendBody,
    TestSendResult,
    run_email_delivery_test,
)
from backend.modules.communications.smtp_sender import (
    SMTP_FROM_ADDRESS_SECRET,
    SMTP_HOST_SECRET,
    SMTP_PASSWORD_SECRET,
    SMTP_PORT_SECRET,
    SMTP_USERNAME_SECRET,
)
from backend.modules.tenants.secrets import (
    TenantSecretError,
    delete_secret,
    list_secret_keys,
    set_secret,
)
from backend.modules.tenants.service import get_tenant_by_id

# The only keys this self-service surface may read or write. Anything else stays
# on the system-admin tenant-secrets route.
_EMAIL_KEYS = frozenset(
    {
        RESEND_API_KEY_SECRET,
        RESEND_FROM_ADDRESS_SECRET,
        RESEND_REPLY_TO_SECRET,
        SMTP_USERNAME_SECRET,
        SMTP_PASSWORD_SECRET,
        SMTP_HOST_SECRET,
        SMTP_PORT_SECRET,
        SMTP_FROM_ADDRESS_SECRET,
    }
)


class EmailSecretRow(BaseModel):
    """Metadata projection of one email-delivery secret. No plaintext is ever
    returned -- only presence and when it was last set. Shape matches the
    system-admin ``/admin/tenants/{id}/secrets`` rows the frontend derives its
    status from, so one derivation serves both surfaces."""

    id: uuid.UUID
    key: str
    last_rotated_at: datetime | None


class SetEmailSecretBody(BaseModel):
    value: str


def _email_rows(session: Session, tenant_id: uuid.UUID) -> list[EmailSecretRow]:
    metas = list_secret_keys(session, tenant_id=tenant_id)
    return [
        EmailSecretRow(id=meta.id, key=meta.key, last_rotated_at=meta.updated_at)
        for meta in metas
        if meta.key in _EMAIL_KEYS
    ]


def _require_email_key(key: str) -> None:
    if key not in _EMAIL_KEYS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"'{key}' is not an email-delivery setting",
        )


router = APIRouter(prefix="/admin/email-delivery", tags=["admin", "email"])


@router.get("", response_model=list[EmailSecretRow])
def list_my_email_config(
    _user: AuthUser = Depends(require_tenant_capability("tenant.communication.manage")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
) -> list[EmailSecretRow]:
    with get_session() as session:
        return _email_rows(session, tenant_id)


@router.put("/secrets/{key}", response_model=list[EmailSecretRow])
def set_my_email_secret(
    key: str,
    body: SetEmailSecretBody,
    user: AuthUser = Depends(require_tenant_capability("tenant.communication.manage")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
) -> list[EmailSecretRow]:
    _require_email_key(key)
    # The tenant's sender carries its password-setup and invitation links, so
    # whoever chooses the mail account can read them and sign in as their
    # recipients.
    require_administrator(user, action="change the email delivery account")
    with get_session() as session:
        try:
            set_secret(
                session,
                tenant_id=tenant_id,
                key=key,
                value=body.value,
                actor_id=parse_actor(user),
            )
        except (TenantSecretError, ValueError) as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        session.commit()
        # Re-list within the same session/transaction -- no second connection.
        return _email_rows(session, tenant_id)


@router.delete("/secrets/{key}", response_model=list[EmailSecretRow])
def clear_my_email_secret(
    key: str,
    user: AuthUser = Depends(require_tenant_capability("tenant.communication.manage")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
) -> list[EmailSecretRow]:
    _require_email_key(key)
    require_administrator(user, action="change the email delivery account")
    with get_session() as session:
        delete_secret(session, tenant_id=tenant_id, key=key)
        session.commit()
        return _email_rows(session, tenant_id)


@router.post("/test-send", response_model=TestSendResult)
def send_my_test_email(
    body: TestSendBody,
    _user: AuthUser = Depends(require_tenant_capability("tenant.communication.manage")),
    tenant_id: uuid.UUID = Depends(require_tenant_context),
) -> TestSendResult:
    with get_session() as session:
        tenant = get_tenant_by_id(session, tenant_id)
        if tenant is None:
            raise HTTPException(status_code=404, detail="Tenant not found")
        try:
            message_id = run_email_delivery_test(
                session,
                tenant_id=tenant_id,
                tenant_name=tenant.name,
                to=body.to,
                provider=body.provider,
            )
        except (EmailTestConfigError, EmailDeliveryError) as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
            ) from exc
    return TestSendResult(delivered=True, provider_message_id=message_id)


__all__ = ["router"]
