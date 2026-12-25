"""Issue a sign-in link and email it, for the page and for administrators.

The secret is returned to nobody: it goes to the address on the guest. An
administrator can therefore invite and re-send but cannot sign in as a guest.
"""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.core.ops.audit_log import record_event
from backend.models.access.guests import Guest
from backend.modules.guests.emails import (
    guest_apps_link_url,
    guest_link_url,
    send_guest_link_email,
)
from backend.modules.guests.sessions import issue_sign_in_link


class DeliveryUnavailable(Exception):
    """Email cannot be sent from this deployment; the message says what to configure."""


def deliver_sign_in_link(
    session: Session,
    *,
    guest: Guest,
    app_workspace_id: uuid.UUID,
    publication_token: str,
    app_name: str,
    tenant_id: uuid.UUID | None,
    requested_by: str,
    apps_page_of: str | None = None,
) -> None:
    """Issue and email one link. Commits nothing beyond the issued row and audit event.

    With ``apps_page_of`` (an organization's slug) the link opens the guest's
    Apps page, signed in to this app, instead of the app itself.

    Raises :class:`DeliveryUnavailable` when the deployment has no public URL or no
    email delivery, and ``SignInLinkRateLimited`` / ``EmailDeliveryError`` as raised.
    """

    if guest.email is None:
        raise DeliveryUnavailable("This person has no email address to send a link to.")
    secret, expires = issue_sign_in_link(
        session, guest=guest, app_workspace_id=app_workspace_id, method="mailbox"
    )
    url = (
        guest_apps_link_url(apps_page_of, publication_token, secret, tenant_id=tenant_id)
        if apps_page_of is not None
        else guest_link_url(publication_token, secret, tenant_id=tenant_id)
    )
    if url is None:
        raise DeliveryUnavailable("Set LODGE_FRONTEND_URL so sign-in links can be built.")
    sent = send_guest_link_email(
        session,
        guest=guest,
        app_name=app_name,
        url=url,
        expires_at=expires,
        tenant_id=tenant_id,
    )
    if not sent:
        raise DeliveryUnavailable(
            "Email delivery is not configured. Add a sender under Integrations first."
        )
    record_event(
        session=session,
        event_type="guest.sign_in_link_issued",
        target_type="guest",
        target_id=str(guest.id),
        details={"app_workspace_id": str(app_workspace_id), "requested_by": requested_by},
    )


__all__ = ["DeliveryUnavailable", "deliver_sign_in_link"]
