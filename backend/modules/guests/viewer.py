"""Who is using a published app, once their credential is verified.

:class:`AppViewer` is the verified guest behind one public request. It is built
by :mod:`backend.modules.guests.identity` (a token from the app owner's identity
provider), :mod:`backend.modules.guests.sessions` (a Lodge sign-in link
session) or :mod:`backend.modules.public_apps.viewer_sessions` (an
organization member's Lodge session exchanged for one app), and by nothing a
client can forge. The refusals below are raised only after a credential
verified, so they may say what is wrong without helping a guesser: the reason
is shown to the person who signed in.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

SignInMethod = Literal["identity_provider", "sign_in_link", "lodge_session"]
#: Issuer recorded for guests signed in by a Lodge-issued link.
LODGE_LINK_ISSUER = "lodge:sign-in-link"


@dataclass(frozen=True)
class AppViewer:
    """A verified guest of one published app."""

    guest_id: uuid.UUID | None
    display_name: str
    email: str | None
    is_minor: bool
    method: SignInMethod
    #: The token's ``sub`` for a provider sign-in, the guest id for a link.
    subject: str
    #: Names the viewer in logs and admission lanes without revealing ``subject``.
    subject_hash: str
    #: The claims the app's policy lets the app read; empty for a link sign-in.
    claims: dict[str, Any] = field(default_factory=dict, repr=False)
    user_id: uuid.UUID | None = None
    session_id: uuid.UUID | None = None
    credential_expires_at: datetime | None = None
    issuer: str | None = None

    @property
    def principal_id(self) -> str:
        return str(self.user_id or self.guest_id)


class ViewerRefused(Exception):
    """A verified credential that may not read: the person is told why."""

    code = "viewer_refused"
    message = "This account cannot use this app."


class GuestSuspended(ViewerRefused):
    code = "guest_suspended"
    message = (
        "Your access to this app has been suspended. Contact the organization that invited you."
    )


class ConsentRequired(ViewerRefused):
    code = "consent_required"
    message = (
        "A parent or guardian must give consent before this account can use the app. "
        "Ask them to sign in and approve it."
    )


def viewer_subject_hash(scope: str, subject: str) -> str:
    return hashlib.sha256(f"{scope}\x00{subject}".encode()).hexdigest()[:32]


__all__ = [
    "LODGE_LINK_ISSUER",
    "AppViewer",
    "ConsentRequired",
    "GuestSuspended",
    "SignInMethod",
    "ViewerRefused",
    "viewer_subject_hash",
]
