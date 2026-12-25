"""Which Lodge account a personal sign-in provider's identity signs in to.

Shared by Sign in with Microsoft and Sign in with Google. An account already
linked to the identity (``auth_provider`` is the provider, ``external_id`` its
stable subject) signs in. Otherwise the identity may link to an existing
password account with the same email, and only when all of these hold:

* The provider vouches for the email. Linking on an unverified email claim
  would let whoever controls the provider account take over a Lodge account
  by typing its address.
* The account is a plain password account. One bound to an organization's
  OIDC or SAML provider, or to another personal provider, stays with it.
* The account's organization has not set up its own single sign-on, which a
  personal sign-in would otherwise bypass.
* The account has no two-step verification, which a personal sign-in would
  otherwise replace with whatever the provider account requires.

No matching account is refused with the ``no_account`` code. The caller
decides whether that person may get a new Free organization instead.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.core.auth.webauthn_passkey import has_passkey
from backend.models.access.mfa import MfaCredential
from backend.models.access.users import User

NO_ACCOUNT = "no_account"
#: The provider verified the email but does not control its mailbox, so it may not link.
EMAIL_NOT_OWNED = "email_not_owned"


class ExternalSignInError(ValueError):
    """A personal sign-in cannot complete.

    ``code`` is the stable reason the login page turns into its own text, so
    a crafted link can never put arbitrary words on Lodge's login page. It is
    also the audit reason.
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def linked_user(session: Session, *, provider: str, subject: str) -> User | None:
    return session.exec(
        select(User).where(User.auth_provider == provider, User.external_id == subject)
    ).first()


def user_with_email(session: Session, email: str) -> User | None:
    return session.exec(select(User).where(func.lower(User.email) == email.lower())).first()


def _has_two_step(session: Session, user: User) -> bool:
    confirmed = session.exec(
        select(MfaCredential.id).where(
            MfaCredential.user_id == user.id, col(MfaCredential.confirmed_at).is_not(None)
        )
    ).first()
    return confirmed is not None or has_passkey(session, user_id=user.id)


def _organization_sso(session: Session, user: User) -> bool:
    if user.tenant_id is None:
        return False
    from backend.core.enterprise_hooks import get_tenant_oidc_config as get_config

    config = get_config(session, tenant_id=user.tenant_id)
    return config is not None and bool(config.enabled)


def _linkable_user(
    session: Session,
    verified_email: str | None,
    refused: type[ExternalSignInError],
    *,
    email_owned: bool,
) -> User:
    if verified_email is None:
        raise refused("email_unverified", "The provider did not verify this email.")
    user = user_with_email(session, verified_email)
    if user is None:
        raise refused(NO_ACCOUNT, "No Lodge account has this email.")
    if user.auth_provider != "local":
        raise refused("other_provider", "Account uses another identity provider.")
    if not email_owned:
        raise refused(
            EMAIL_NOT_OWNED, "The provider verified this email but does not control its mailbox."
        )
    return user


def refuse_bypass(session: Session, user: User, refused: type[ExternalSignInError]) -> None:
    """Checked on every sign-in, not only the first: an organization can set up
    its own single sign-on, and a person can turn on two-step verification,
    after the account was linked."""
    if not user.is_active:
        raise refused("user_deactivated", "Account is deactivated.")
    if _organization_sso(session, user):
        raise refused("organization_sso", "Organization has its own SSO.")
    if _has_two_step(session, user):
        raise refused("two_step_enabled", "Account uses two-step verification.")


def resolve_external_user(
    session: Session,
    *,
    provider: str,
    subject: str,
    verified_email: str | None,
    display_name: str,
    refused: type[ExternalSignInError],
    email_owned: bool = True,
) -> tuple[User, bool]:
    """The account the identity signs in to, and whether this sign-in linked it.

    ``email_owned`` is False when the provider verified the email but does not
    control its mailbox: such an identity never links to an existing password
    account (``email_not_owned``), though with no account it can still sign up.
    Raises ``refused`` with a stable code. The caller commits.
    """
    user = linked_user(session, provider=provider, subject=subject)
    linked_now = user is None
    if user is None:
        user = _linkable_user(session, verified_email, refused, email_owned=email_owned)
    refuse_bypass(session, user, refused)
    if linked_now:
        user.auth_provider = provider
        user.external_id = subject
    if linked_now or user.display_name != display_name:
        user.display_name = display_name
        user.updated_at = datetime.now(timezone.utc)
    session.add(user)
    session.flush()
    return user, linked_now


__all__ = [
    "EMAIL_NOT_OWNED",
    "NO_ACCOUNT",
    "ExternalSignInError",
    "linked_user",
    "refuse_bypass",
    "resolve_external_user",
    "user_with_email",
]
