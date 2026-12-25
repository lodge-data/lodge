"""Which Lodge account a Google identity signs in to.

The shared personal sign-in rules apply (``core.auth.external_accounts``): an
account linked to the Google subject (``auth_provider == "google"``,
``external_id`` is Google's ``sub``) signs in, else a plain password account
with the Google-verified email links, unless its organization has its own
single sign-on or it uses two-step verification. Only an address Google
controls links (Gmail, or a Workspace account on its own domain): a consumer
Google account on a work address is refused with ``email_not_owned``, since
it may outlive its owner's mailbox. A person with no account is
refused with ``no_account``; the route creates a Free organization for them
when self-serve signup is enabled.
"""

from __future__ import annotations

from sqlmodel import Session

from backend.core.auth.external_accounts import resolve_external_user
from backend.core.auth.google.signin import GoogleIdentity, GoogleSignInError
from backend.models.access.users import User

AUTH_PROVIDER = "google"


class GoogleAccountRefused(GoogleSignInError):
    """A refusal of a verified identity; ``code`` is also the audit reason."""


def resolve_google_user(session: Session, identity: GoogleIdentity) -> tuple[User, bool]:
    """The account ``identity`` signs in to, and whether this sign-in linked it.

    The caller commits.
    """
    return resolve_external_user(
        session,
        provider=AUTH_PROVIDER,
        subject=identity.subject,
        verified_email=identity.verified_email,
        display_name=identity.display_name,
        refused=GoogleAccountRefused,
        email_owned=identity.owns_email,
    )


__all__ = ["AUTH_PROVIDER", "GoogleAccountRefused", "resolve_google_user"]
