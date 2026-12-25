"""Auth/onboarding email delivery (password-setup invites).

Sender resolution order, per deployment policy:

1. The user's tenant Resend integration (encrypted tenant secrets) when
   both the API key and from-address are configured.
2. The platform-level env sender (``LODGE_PLATFORM_EMAIL_*``), so a
   fresh customer deployment can email invites before any tenant
   integration exists.
3. Neither configured: no email is attempted (returns ``False``) and
   the caller falls back to the copy-the-link flow. Dev/demo stacks
   live here on purpose; invite emails only go out on real
   deployments.

Emails need an absolute URL, so a configured ``LODGE_FRONTEND_URL`` is
required too; without it the flow also falls back to the link.
"""

from __future__ import annotations

import logging
import re
import uuid
from datetime import datetime
from urllib.parse import quote

from sqlmodel import Session

from backend.config import settings
from backend.core.auth.password_setup import absolute_password_setup_url
from backend.models.access.users import User
from backend.modules.communications.email_i18n import EmailCopy, email_copy
from backend.modules.communications.email_sender import (
    ResendSender,
    resolve_tenant_resend_sender,
    send_resend_email,
)
from backend.modules.tenants.locales import (
    SUPPORTED_LOCALES,
    get_effective_user_locale,
    get_tenant_default_locale,
)

logger = logging.getLogger(__name__)


def resolve_onboarding_sender(session: Session, tenant_id: uuid.UUID | None) -> ResendSender | None:
    """The sender identity for auth/onboarding mail, or None when the
    deployment has no email delivery configured."""
    tenant_sender = resolve_tenant_resend_sender(session, tenant_id)
    if tenant_sender is not None:
        return tenant_sender
    if settings.platform_email_api_key and settings.platform_email_from_address:
        return ResendSender(
            api_key=settings.platform_email_api_key,
            from_address=settings.platform_email_from_address,
            reply_to=settings.platform_email_reply_to or None,
        )
    return None


def send_password_setup_email(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    email: str,
    display_name: str,
    setup_path: str,
    expires_at: datetime,
) -> bool:
    """Email the password-setup link to the user.

    Returns True when the email was sent, False when the deployment has
    no email delivery configured (the caller falls back to the copy-the-
    link flow). Raises :class:`EmailDeliveryError` when a sender IS
    configured but the send fails; callers surface that to the admin and
    still fall back to the link, never blocking user creation.
    """
    sender = resolve_onboarding_sender(session, tenant_id)
    if sender is None:
        return False
    url = absolute_password_setup_url(setup_path, tenant_id=tenant_id)
    if url is None:
        logger.warning(
            "email delivery is configured but LODGE_FRONTEND_URL is not set; "
            "cannot build an absolute password-setup link, falling back to "
            "the copy-the-link flow"
        )
        return False
    app_name = settings.app_name or "Lodge"
    copy = email_copy(get_tenant_default_locale(session, tenant_id=tenant_id))
    expires_label = expires_at.strftime("%Y-%m-%d %H:%M UTC")
    # display_name is admin-supplied free text destined for a real
    # mailbox from the platform sender; collapse control characters so
    # it cannot reshape the message body.
    safe_name = re.sub(r"[\r\n\t]+", " ", display_name).strip() or email
    text = copy.setup_body.format(
        name=safe_name,
        app_name=app_name,
        url=url,
        expires=expires_label,
    )
    send_resend_email(
        api_key=sender.api_key,
        from_address=sender.from_address,
        to=email,
        subject=copy.setup_subject.format(app_name=app_name),
        text=text,
        reply_to=sender.reply_to,
    )
    return True


def send_password_reset_email(
    session: Session, *, user: User, path: str, expires_at: datetime
) -> bool:
    sender = resolve_onboarding_sender(session, user.tenant_id)
    url = absolute_password_setup_url(path, tenant_id=user.tenant_id)
    if sender is None or not url:
        return False
    copy = email_copy(get_effective_user_locale(session, user=user))
    send_resend_email(
        api_key=sender.api_key,
        from_address=sender.from_address,
        to=user.email,
        subject=copy.reset_subject,
        text=copy.reset_body.format(url=url, expires=expires_at.strftime("%Y-%m-%d %H:%M UTC")),
        reply_to=sender.reply_to,
    )
    return True


def send_self_serve_verification_email(
    session: Session,
    *,
    email: str,
    locale: str | None,
    token: str,
    expires_at: datetime,
) -> None:
    """Send the mailbox-verification link for public email signup.

    Unlike admin onboarding, this has no copy-link fallback: exposing a
    verification token in a public API response would let the caller provision
    without proving mailbox ownership.
    """
    sender = resolve_onboarding_sender(session, None)
    origin = (settings.frontend_url or "").strip().rstrip("/")
    if sender is None or not origin:
        raise RuntimeError("Self-serve email delivery is not configured.")
    if locale and locale not in SUPPORTED_LOCALES:
        locale = locale.split("-")[0].lower()
    copy = email_copy(locale)
    url = f"{origin}/api/self-serve/verify?token={quote(token, safe='')}"
    expires_label = expires_at.strftime("%Y-%m-%d %H:%M UTC")
    text = copy.verification_body.format(url=url, expires=expires_label)
    send_resend_email(
        api_key=sender.api_key,
        from_address=sender.from_address,
        to=email,
        subject=copy.verification_subject,
        text=text,
        reply_to=sender.reply_to,
    )


def _plan_line(copy: EmailCopy, *, growth_trial: bool, trial_already_used: bool) -> str:
    if growth_trial:
        return f"{copy.welcome_growth_trial}\n\n"
    if trial_already_used:
        return f"{copy.welcome_free_after_trial}\n\n"
    return ""


def send_self_serve_welcome_email(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    email: str,
    display_name: str,
    path: str,
    growth_trial: bool = False,
    trial_already_used: bool = False,
) -> bool:
    """Tell a new self-serve organization's admin where their workspace is.

    ``growth_trial`` adds one line saying the cardless Growth trial is on.
    ``trial_already_used`` instead says the organization is on Free because
    this email already had its trial, for someone who asked for the trial.

    Returns False when no sender or public origin is configured. Raises
    :class:`EmailDeliveryError` when the provider refuses the message, so the
    sweep that calls it retries.
    """
    from backend.core.enterprise_hooks import link_origin

    sender = resolve_onboarding_sender(session, tenant_id)
    origin = link_origin(tenant_id)
    if sender is None or not origin:
        return False
    url = f"{origin}{path}"
    copy = email_copy(get_tenant_default_locale(session, tenant_id=tenant_id))
    safe_name = re.sub(r"[\r\n\t]+", " ", display_name).strip() or email
    send_resend_email(
        api_key=sender.api_key,
        from_address=sender.from_address,
        to=email,
        subject=copy.welcome_subject,
        text=copy.welcome_body.format(
            name=safe_name,
            url=url,
            trial=_plan_line(
                copy, growth_trial=growth_trial, trial_already_used=trial_already_used
            ),
        ),
        reply_to=sender.reply_to,
    )
    return True


__all__ = [
    "resolve_onboarding_sender",
    "send_self_serve_welcome_email",
    "send_self_serve_verification_email",
    "send_password_reset_email",
    "send_password_setup_email",
]
