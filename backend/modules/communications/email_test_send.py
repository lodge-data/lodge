"""Shared 'send one real test email' logic for a tenant's email config.

Both the system-admin tenant-integrations route and the tenant self-service
Email delivery route verify a tenant's configuration the same way: send one
deterministic email through the tenant's Resend or SMTP config. This is the one
place that logic lives so the two surfaces can never drift.

The send is a real external provider call, intentionally not gated by any test-
mode simulation: there is no pipeline run involved and the operator is
explicitly exercising their own configuration.

Config problems raise :class:`EmailTestConfigError` (the caller maps it to a 422
with the actionable message); provider failures raise
:class:`~backend.modules.communications.email_sender.EmailDeliveryError`. Neither
carries any secret.
"""

from __future__ import annotations

import uuid
from typing import Optional

from pydantic import BaseModel
from sqlmodel import Session

from backend.modules.communications.email_i18n import email_copy
from backend.modules.tenants.locales import get_tenant_default_locale


class TestSendBody(BaseModel):
    """Request body shared by both test-send routes (system-admin by tenant id
    and tenant self-service). ``to`` is operator-supplied; ``provider`` selects
    ``"resend"`` (default) or ``"smtp"``."""

    to: str
    provider: str = "resend"


class TestSendResult(BaseModel):
    """Success projection shared by both test-send routes. Carries the provider
    message id so the operator can correlate the send; no secret is echoed."""

    delivered: bool
    provider_message_id: Optional[str] = None


class EmailTestConfigError(Exception):
    """A required piece of the tenant's email config is missing. The message is
    operator-facing and names exactly what to set."""


def run_email_delivery_test(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    tenant_name: str,
    to: str,
    provider: str,
) -> Optional[str]:
    """Send one deterministic test email for ``tenant_id`` and return the
    provider message id (may be ``None`` if the provider omitted it).

    ``provider`` is ``"resend"`` or ``"smtp"``. Raises
    :class:`EmailTestConfigError` when the selected provider's config is
    incomplete, or ``EmailDeliveryError`` on a provider/validation failure.
    """
    from backend.modules.communications.email_sender import (
        RESEND_API_KEY_SECRET,
        RESEND_FROM_ADDRESS_SECRET,
        RESEND_REPLY_TO_SECRET,
        send_tenant_email,
    )
    from backend.modules.tenants.secrets import get_secret

    normalized = (provider or "resend").strip().lower()
    if normalized not in ("resend", "smtp"):
        raise EmailTestConfigError("test-send provider must be 'resend' or 'smtp'")

    if normalized == "smtp":
        return _run_smtp_test(session, tenant_id=tenant_id, tenant_name=tenant_name, to=to)

    api_key = get_secret(session, tenant_id=tenant_id, key=RESEND_API_KEY_SECRET)
    if not api_key:
        raise EmailTestConfigError(
            "Resend API key is not configured. Add it in Email delivery settings first."
        )
    from_address = get_secret(session, tenant_id=tenant_id, key=RESEND_FROM_ADDRESS_SECRET)
    if not from_address:
        raise EmailTestConfigError(
            "Resend from address is not configured. Add a verified sender address first."
        )
    reply_to = get_secret(session, tenant_id=tenant_id, key=RESEND_REPLY_TO_SECRET)

    # Deterministic body (no timestamp): a stable body keeps this side-effect-
    # free to reason about, and the send itself is the proof.
    copy = email_copy(get_tenant_default_locale(session, tenant_id=tenant_id))
    text = copy.resend_test_body.format(tenant=tenant_name)
    result = send_tenant_email(
        session,
        tenant_id=tenant_id,
        from_address=from_address,
        to=to,
        subject=copy.delivery_test_subject,
        text=text,
        reply_to=reply_to,
    )
    return result.get("provider_message_id")


def _run_smtp_test(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    tenant_name: str,
    to: str,
) -> Optional[str]:
    from backend.modules.communications.smtp_sender import (
        SMTP_PASSWORD_SECRET,
        SMTP_USERNAME_SECRET,
        send_tenant_smtp_email,
    )
    from backend.modules.tenants.secrets import get_secret

    if not get_secret(session, tenant_id=tenant_id, key=SMTP_USERNAME_SECRET):
        raise EmailTestConfigError(
            "SMTP username is not configured. Add it in Email delivery (SMTP) settings first."
        )
    if not get_secret(session, tenant_id=tenant_id, key=SMTP_PASSWORD_SECRET):
        raise EmailTestConfigError(
            "SMTP password is not configured. Add the App Password in Email "
            "delivery (SMTP) settings first."
        )
    copy = email_copy(get_tenant_default_locale(session, tenant_id=tenant_id))
    text = copy.smtp_test_body.format(tenant=tenant_name)
    result = send_tenant_smtp_email(
        session,
        tenant_id=tenant_id,
        to=to,
        subject=copy.delivery_test_subject,
        text=text,
    )
    return result.get("provider_message_id")


__all__ = [
    "EmailTestConfigError",
    "TestSendBody",
    "TestSendResult",
    "run_email_delivery_test",
]
