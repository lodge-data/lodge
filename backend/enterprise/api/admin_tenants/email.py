"""Email-delivery verification for the admin Integrations page.

Sending a real email is the only way to prove a tenant's Resend or SMTP
config actually delivers: test-mode pipeline runs skip email writebacks, so
short of a full live activation there is nothing to observe. This route lets an
operator send one deterministic test email with a single click.

The send is a real external provider call and is intentionally not gated by any
test-mode simulation: there is no pipeline run involved, and the operator is
explicitly exercising their own configuration. The shared send logic lives in
:mod:`backend.modules.communications.email_test_send`, so this system-admin
route and the tenant self-service route can never drift.

The route is system-admin gated exactly like the tenant-secrets routes it sits
beside -- the tenant id is a path parameter, so a tenant-scoped admin must never
reach another tenant's sender.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status

from backend.api.auth import require_system_admin
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.modules.communications.email_sender import EmailDeliveryError
from backend.modules.communications.email_test_send import (
    EmailTestConfigError,
    TestSendBody,
    TestSendResult,
    run_email_delivery_test,
)
from backend.modules.tenants.service import get_tenant_by_id

router = APIRouter()


@router.post(
    "/{tenant_id}/email/test-send",
    response_model=TestSendResult,
)
def send_test_email_endpoint(
    tenant_id: uuid.UUID,
    body: TestSendBody,
    _admin: AuthUser = Depends(require_system_admin),
) -> TestSendResult:
    """Send one deterministic test email through the tenant's configured
    provider to verify delivery.

    Error posture (never a 500 for a config problem):

    * 404 if the tenant is missing or soft-deleted (matches the rest of this
      router's anti-enumeration posture).
    * 422 with an actionable message if the provider config is incomplete or
      the provider rejects the send, so the operator sees exactly what to fix.
    """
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
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
    return TestSendResult(delivered=True, provider_message_id=message_id)
