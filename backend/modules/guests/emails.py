"""The emailed sign-in link of a guest.

Sent through the tenant's own email integration, else the platform sender, as
password setup is. It goes only to the address on the guest, and the secret
travels in the URL fragment so it reaches no server log and no ``Referer``; the
hosted page reads it and exchanges it.
"""

from __future__ import annotations

import logging
import re
import uuid
from datetime import datetime
from urllib.parse import quote

from sqlmodel import Session

from backend.config import settings
from backend.core.enterprise_hooks import link_origin
from backend.models.access.guests import Guest
from backend.modules.communications.email_i18n import email_copy
from backend.modules.communications.email_sender import send_resend_email
from backend.modules.communications.onboarding_email import resolve_onboarding_sender
from backend.modules.tenants.locales import get_tenant_default_locale

logger = logging.getLogger(__name__)

#: The fragment parameter the hosted page reads the link secret from.
LINK_FRAGMENT_PARAM = "lodge_guest_link"
#: On the Apps page, the fragment parameter naming the app the link signs in to.
APP_FRAGMENT_PARAM = "lodge_guest_app"


def guest_link_url(
    publication_token: str, secret: str, *, tenant_id: uuid.UUID | None
) -> str | None:
    """The absolute sign-in URL on the tenant's email-link domain or the
    deployment origin, or ``None`` when neither exists."""

    origin = link_origin(tenant_id)
    if not origin:
        return None
    return f"{origin}/a/{publication_token}#{LINK_FRAGMENT_PARAM}={secret}"


def guest_apps_link_url(
    organization_slug: str, publication_token: str, secret: str, *, tenant_id: uuid.UUID | None
) -> str | None:
    """The absolute sign-in URL of the guest's Apps page, or ``None`` with no origin.

    The link signs in to ``publication_token``'s app, one the guest was granted;
    the Apps page exchanges it there and lists the rest.
    """

    origin = link_origin(tenant_id)
    if not origin:
        return None
    return (
        f"{origin}/apps?org={quote(organization_slug, safe='')}"
        f"#{LINK_FRAGMENT_PARAM}={secret}&{APP_FRAGMENT_PARAM}={publication_token}"
    )


def send_guest_link_email(
    session: Session,
    *,
    guest: Guest,
    app_name: str,
    url: str,
    expires_at: datetime,
    tenant_id: uuid.UUID | None,
) -> bool:
    """Email the link. ``False`` when the deployment has no email delivery configured;
    raises ``EmailDeliveryError`` when it does and the send fails."""

    sender = resolve_onboarding_sender(session, tenant_id)
    if sender is None or guest.email is None:
        return False
    copy = email_copy(get_tenant_default_locale(session, tenant_id=tenant_id))
    # Names and app titles are tenant-authored text going out from a real sender.
    safe_name = re.sub(r"[\r\n\t]+", " ", guest.display_name).strip() or guest.email
    safe_app = re.sub(r"[\r\n\t]+", " ", app_name).strip() or settings.app_name
    send_resend_email(
        api_key=sender.api_key,
        from_address=sender.from_address,
        to=guest.email,
        subject=copy.guest_link_subject.format(app=safe_app),
        text=copy.guest_link_body.format(
            name=safe_name,
            app=safe_app,
            url=url,
            expires=expires_at.strftime("%Y-%m-%d %H:%M UTC"),
        ),
        reply_to=sender.reply_to,
    )
    return True


__all__ = [
    "APP_FRAGMENT_PARAM",
    "LINK_FRAGMENT_PARAM",
    "guest_apps_link_url",
    "guest_link_url",
    "send_guest_link_email",
]
