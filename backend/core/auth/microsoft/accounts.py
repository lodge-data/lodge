"""Which Lodge account a Microsoft identity signs in to.

The rules are the shared personal sign-in rules (``core.auth.external_accounts``):
an account linked to the identity (``auth_provider == "microsoft"``,
``external_id == "<tid>:<oid>"``) signs in, else a plain password account with
the email Microsoft vouches for (``MicrosoftIdentity.verified_email``) links,
unless its organization has its own single sign-on or it uses two-step
verification.

A person with no Lodge account is refused here with ``no_account``. The Sign
in with Microsoft route then creates a Free organization for them when
self-serve signup is enabled and Microsoft vouches for their email; an
unverified email never creates or links an account. The Microsoft Marketplace
landing page creates the purchasing organization itself.
"""

from __future__ import annotations

from sqlmodel import Session

from backend.core.auth.external_accounts import resolve_external_user
from backend.core.auth.microsoft.entra_tokens import MicrosoftIdentity
from backend.core.auth.microsoft.signin import MicrosoftSignInError
from backend.models.access.users import User

AUTH_PROVIDER = "microsoft"


class MicrosoftAccountRefused(MicrosoftSignInError):
    """A refusal of a verified identity; ``code`` is also the audit reason."""


def resolve_signin_user(session: Session, identity: MicrosoftIdentity) -> tuple[User, bool]:
    """The account ``identity`` signs in to, and whether this sign-in linked it.

    The caller commits.
    """
    return resolve_external_user(
        session,
        provider=AUTH_PROVIDER,
        subject=identity.subject,
        verified_email=identity.verified_email,
        display_name=identity.display_name,
        refused=MicrosoftAccountRefused,
        email_owned=identity.owns_email,
    )


__all__ = [
    "AUTH_PROVIDER",
    "MicrosoftAccountRefused",
    "resolve_signin_user",
]
