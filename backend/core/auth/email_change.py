"""Moving an account's login email to a new address its owner proves they control.

A change starts from the person's own settings (after they confirm it is them)
or from an administrator of their organization. Either way it only takes
effect when someone opens the single-use link sent to the new address, so an
administrator can start a change but never set an address directly. Only the
SHA-256 hash of the link's token is stored, the same way signup verification
stores its token (``hash_verification_token``).

An address that already belongs to another account is refused without telling
the requester: the request looks the same as any other, and the new address
gets a notice instead of a link. That keeps this form from revealing which
addresses have accounts, which signup does not reveal either.

Accounts whose email comes from their organization's single sign-on (OIDC,
SAML, SCIM) cannot change it here: the identity provider would put the old
address back or sign in a different account. Accounts linked to Google or
Microsoft keep signing in, because those sign-ins find the account by the
provider's stable subject id, never by email.
"""

from __future__ import annotations

import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal, cast

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from backend.core.auth.external_accounts import user_with_email
from backend.core.auth.password_setup import invalidate_password_links
from backend.models.access.email_change_requests import (
    CANCELLED,
    CONFIRMED,
    PENDING,
    REPLACED,
    EmailChangeRequest,
)
from backend.models.access.users import User
from backend.modules.tenants.self_serve import (
    SelfServeSignupError,
    hash_verification_token,
    normalize_email,
)

_LINK_LIFETIME = timedelta(hours=24)
#: Google and Microsoft sign-ins find an account by the provider's subject id, not email.
_PERSONAL_PROVIDERS = ("google", "microsoft")
_CHANGEABLE_PROVIDERS = frozenset({"local", *_PERSONAL_PROVIDERS})
_TAKEN = "This address already has a Lodge account, so it cannot be used for this one."
ReauthMethod = Literal["password", "google", "microsoft"]


class EmailChangeError(ValueError):
    """A refusal with a stable ``code`` the API and the confirm page key on."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class StartedChange:
    request: EmailChangeRequest
    token: str
    #: The new address belongs to another account: send it a notice, not the link.
    address_taken: bool


@dataclass(frozen=True)
class _ConfirmedChange:
    user: User
    old_email: str
    new_email: str
    changed_at: datetime
    by_administrator: bool


def _now() -> datetime:
    return datetime.now(timezone.utc)


def change_refusal(user: User) -> str | None:
    """Why this account's login email cannot change here, or None when it can."""
    if not user.is_active:
        return "This account is deactivated."
    if user.auth_provider in ("oidc", "saml"):
        return (
            "This account's email comes from your organization's single sign-on. "
            "Change it with your identity provider."
        )
    if user.auth_provider not in _CHANGEABLE_PROVIDERS:
        return "This account's email cannot be changed."
    return None


def reauth_method(user: User) -> ReauthMethod | None:
    """How the person confirms it is them before changing their own email.

    ``"password"`` when the account has one. An account that signs in only
    with Google or Microsoft confirms by signing in with that provider again
    (``"google"`` or ``"microsoft"``). None when neither applies, so only an
    administrator can start the change.
    """
    if change_refusal(user) is not None:
        return None
    if user.hashed_password:
        return "password"
    if user.auth_provider in _PERSONAL_PROVIDERS:
        return cast(ReauthMethod, user.auth_provider)
    return None


def pending_request(session: Session, user_id: uuid.UUID) -> EmailChangeRequest | None:
    """The account's unexpired pending request, if any."""
    return session.exec(
        select(EmailChangeRequest).where(
            EmailChangeRequest.user_id == user_id,
            EmailChangeRequest.status == PENDING,
            EmailChangeRequest.expires_at > _now(),
        )
    ).first()


def _finish_pending(session: Session, user_id: uuid.UUID, status: str) -> bool:
    row = session.exec(
        select(EmailChangeRequest)
        .where(EmailChangeRequest.user_id == user_id, EmailChangeRequest.status == PENDING)
        .with_for_update()
    ).first()
    if row is None:
        return False
    row.status = status
    row.finished_at = _now()
    session.add(row)
    session.flush()
    return True


def _locked_user(session: Session, user_id: uuid.UUID) -> User:
    return session.exec(
        select(User)
        .where(User.id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one()


def start_email_change(
    session: Session, *, user: User, new_email: str, requested_by_user_id: uuid.UUID
) -> StartedChange:
    """Replace any pending request with one for ``new_email``. The caller commits.

    The account row is locked first, so two requests at once cannot both
    stay pending.
    """
    locked = _locked_user(session, user.id)
    refusal = change_refusal(locked)
    if refusal is not None:
        raise EmailChangeError("not_changeable", refusal)
    try:
        normalized, _domain = normalize_email(new_email)
    except SelfServeSignupError as exc:
        raise EmailChangeError("invalid_email", str(exc)) from exc
    if normalized == locked.email.lower():
        raise EmailChangeError("same_email", "This is already the login email for this account.")
    address_taken = user_with_email(session, normalized) is not None
    _finish_pending(session, locked.id, REPLACED)
    token = secrets.token_urlsafe(32)
    row = EmailChangeRequest(
        user_id=locked.id,
        new_email=normalized,
        token_hash=hash_verification_token(token),
        status=PENDING,
        expires_at=_now() + _LINK_LIFETIME,
        requested_by_user_id=requested_by_user_id,
    )
    session.add(row)
    session.flush()
    return StartedChange(request=row, token=token, address_taken=address_taken)


def cancel_email_change(session: Session, user_id: uuid.UUID) -> bool:
    """Withdraw the account's pending request. The caller commits."""
    return _finish_pending(session, user_id, CANCELLED)


def confirm_email_change(session: Session, token: str) -> _ConfirmedChange:
    """Move the account to the request's new address. The caller commits.

    Raises :class:`EmailChangeError` with ``invalid``, ``used``,
    ``withdrawn``, ``expired``, ``taken`` or ``not_changeable``. Unused
    password setup links die with the old address, since they were sent
    there.
    """
    row = session.exec(
        select(EmailChangeRequest)
        .where(EmailChangeRequest.token_hash == hash_verification_token(token))
        .with_for_update()
    ).first()
    if row is None:
        raise EmailChangeError(
            "invalid", "This link is not valid. Check that you copied all of it."
        )
    if row.status == CONFIRMED:
        raise EmailChangeError("used", "This link was already used. Sign in with your new email.")
    if row.status != PENDING:
        raise EmailChangeError(
            "withdrawn", "This change was cancelled or replaced by a newer request."
        )
    if row.expires_at <= _now():
        raise EmailChangeError("expired", "This link has expired. Request the change again.")
    user = _locked_user(session, row.user_id)
    refusal = change_refusal(user)
    if refusal is not None:
        raise EmailChangeError("not_changeable", refusal)
    holder = user_with_email(session, row.new_email)
    if holder is not None and holder.id != user.id:
        raise EmailChangeError("taken", _TAKEN)
    now = _now()
    old_email, new_email = user.email, row.new_email
    try:
        # Another account can take the address between the check and the
        # write. The savepoint keeps that refusal from spoiling the caller's
        # transaction.
        with session.begin_nested():
            user.email = new_email
            user.email_verified_at = now
            user.updated_at = now
            row.status = CONFIRMED
            row.finished_at = now
            invalidate_password_links(session, user.id, now)
            session.add(user)
            session.add(row)
            session.flush()
    except IntegrityError as exc:
        raise EmailChangeError("taken", _TAKEN) from exc
    return _ConfirmedChange(
        user=user,
        old_email=old_email,
        new_email=new_email,
        changed_at=now,
        by_administrator=row.by_administrator,
    )


__all__ = [
    "ReauthMethod",
    "EmailChangeError",
    "StartedChange",
    "cancel_email_change",
    "change_refusal",
    "confirm_email_change",
    "pending_request",
    "reauth_method",
    "start_email_change",
]
