"""A guest's own password and authenticator: setting, changing and resetting them.

A guest's first sign-in to a hosted app is always by an emailed link or Google.
After that they may choose a password and pair an authenticator app (TOTP),
and from then on sign in with email, password and code
(:mod:`backend.modules.guests.password_sign_in`). The credential belongs to the
guest, so to one tenant: it is unrelated to any Lodge user account.

A change is staged first. :func:`start_enrollment` writes the new password hash
and authenticator into the ``pending_*`` columns and answers the secret once;
:func:`finish_enrollment` makes them live only after the guest types a code from
that authenticator, then ends every other session of the guest. Three kinds:

* ``set``: the guest has no password yet.
* ``changed``: the guest typed their current password. The authenticator and
  recovery codes are kept, and the code proves the guest still holds it.
* ``reset``: the guest forgot the password. Only a session that began by an
  emailed link or Google within :data:`RESET_WINDOW` may do this, so the guest
  has just proved they control the address. A new authenticator and new
  recovery codes replace the old ones.

Lodge's own hasher (bcrypt, :mod:`backend.core.auth.local`) and TOTP helpers
(:mod:`backend.core.auth.totp`) do the cryptography. The TOTP secret is stored
encrypted and only hashes of the password and recovery codes are kept.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal

import segno
from sqlmodel import Session, col, select

from backend.core.auth.local import hash_password, verify_password
from backend.core.auth.totp import (
    generate_recovery_codes,
    generate_secret,
    hash_recovery_code,
    matched_totp_step,
    provisioning_uri,
)
from backend.core.connectors.security.crypto import decrypt_string, encrypt_string
from backend.models.access.guests import Guest, GuestCredential, GuestSession
from backend.modules.guests.sessions import revoke_sessions
from backend.modules.guests.state_guard import guest_state_write

#: Shortest password accepted, in characters.
PASSWORD_MIN_CHARS = 12
#: bcrypt reads only the first 72 bytes, so a longer password is refused
#: rather than silently cut.
PASSWORD_MAX_BYTES = 72
#: How long a staged change waits for its confirming code.
ENROLLMENT_TTL = timedelta(minutes=15)
#: How recent an emailed-link or Google sign-in must be to reset a password.
RESET_WINDOW = timedelta(minutes=15)

EnrollmentKind = Literal["set", "changed", "reset"]


class PasswordRejected(ValueError):
    """The new password does not meet the rules; the message says which."""


class ChangeRefused(Exception):
    """The session may not change the password as asked."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class ConfirmationFailed(Exception):
    """No staged change, it expired, or the code does not match it."""


@dataclass(frozen=True)
class Authenticator:
    """A new TOTP secret, shown once so the guest can add it to an app."""

    secret: str
    provisioning_uri: str
    #: The otpauth URL as an inline SVG QR code, so the page loads no image.
    qr_svg_data_url: str


@dataclass(frozen=True)
class EnrollmentStarted:
    kind: EnrollmentKind
    expires_at: datetime
    #: ``None`` when the guest keeps their current authenticator.
    authenticator: Authenticator | None
    #: Shown once; ``None`` when the current recovery codes are kept.
    recovery_codes: list[str] | None


@dataclass(frozen=True)
class CredentialState:
    password_set: bool
    #: The session may reset the password without the current one.
    can_reset: bool


def _now() -> datetime:
    return datetime.now(timezone.utc)


def credential_for(
    session: Session, guest_id: uuid.UUID, *, lock: bool = False
) -> GuestCredential | None:
    query = select(GuestCredential).where(col(GuestCredential.guest_id) == guest_id)
    if lock:
        query = query.with_for_update()
    return session.exec(query).first()


def password_is_set(session: Session, guest_id: uuid.UUID) -> bool:
    credential = credential_for(session, guest_id)
    return credential is not None and credential.confirmed_at is not None


def password_set_for(session: Session, guest_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """The guests among ``guest_ids`` who have a confirmed password."""

    if not guest_ids:
        return set()
    rows = session.exec(
        select(GuestCredential.guest_id).where(
            col(GuestCredential.guest_id).in_(guest_ids),
            col(GuestCredential.confirmed_at).is_not(None),
        )
    ).all()
    return set(rows)


def check_new_password(password: str) -> None:
    if len(password) < PASSWORD_MIN_CHARS:
        raise PasswordRejected(f"Use at least {PASSWORD_MIN_CHARS} characters.")
    if len(password.encode()) > PASSWORD_MAX_BYTES:
        raise PasswordRejected(
            f"Use at most {PASSWORD_MAX_BYTES} bytes. Some letters and symbols count as more "
            "than one."
        )
    if not password.strip():
        raise PasswordRejected("A password cannot be only spaces.")


def _may_reset(row: GuestSession, now: datetime) -> bool:
    return row.method in ("mailbox", "identity_provider") and row.created_at > now - RESET_WINDOW


def credential_state(
    session: Session, *, guest_id: uuid.UUID, signed_in: GuestSession
) -> CredentialState:
    return CredentialState(
        password_set=password_is_set(session, guest_id),
        can_reset=_may_reset(signed_in, _now()),
    )


def _qr_data_url(uri: str) -> str:
    return segno.make(uri, error="m").svg_data_uri(scale=5, border=2)


def _new_authenticator(account: str, issuer: str) -> tuple[Authenticator, str]:
    secret = generate_secret()
    uri = provisioning_uri(secret=secret, account_email=account, issuer=issuer)
    return Authenticator(secret, uri, _qr_data_url(uri)), encrypt_string(secret)


def _kind(
    credential: GuestCredential | None,
    signed_in: GuestSession,
    current_password: str | None,
    now: datetime,
) -> EnrollmentKind:
    if credential is None or credential.confirmed_at is None or credential.password_hash is None:
        return "set"
    if current_password:
        if not verify_password_bounded(current_password, credential.password_hash):
            raise ChangeRefused("current_password_wrong", "The current password is not right.")
        return "changed"
    if _may_reset(signed_in, now):
        return "reset"
    raise ChangeRefused(
        "current_password_required",
        "Enter your current password, or use Forgot password to get a sign-in link.",
    )


def verify_password_bounded(password: str, hashed: str) -> bool:
    """bcrypt verification that refuses, rather than truncates, an over-long password."""

    if len(password.encode()) > PASSWORD_MAX_BYTES:
        return False
    return verify_password(password, hashed)


@guest_state_write("credential.enroll")
def start_enrollment(
    session: Session,
    *,
    guest: Guest,
    signed_in: GuestSession,
    password: str,
    current_password: str | None,
    issuer: str,
) -> EnrollmentStarted:
    """Stage a new password (and, unless changing, a new authenticator)."""

    if signed_in.guest_id != guest.id or guest.email is None:
        raise ChangeRefused("not_your_session", "Sign in again to change your password.")
    check_new_password(password)
    now = _now()
    credential = credential_for(session, guest.id, lock=True)
    kind = _kind(credential, signed_in, current_password, now)
    if credential is None:
        credential = GuestCredential(tenant_id=guest.tenant_id, guest_id=guest.id)
    authenticator: Authenticator | None = None
    recovery_codes: list[str] | None = None
    if kind == "changed":
        credential.pending_totp_secret_encrypted = credential.totp_secret_encrypted
        credential.pending_recovery_codes_hashed = list(credential.recovery_codes_hashed)
    else:
        authenticator, encrypted = _new_authenticator(guest.email, issuer)
        recovery_codes = generate_recovery_codes()
        credential.pending_totp_secret_encrypted = encrypted
        credential.pending_recovery_codes_hashed = [
            hash_recovery_code(code) for code in recovery_codes
        ]
    credential.pending_password_hash = hash_password(password)
    credential.pending_kind = kind
    credential.pending_expires_at = now + ENROLLMENT_TTL
    session.add(credential)
    return EnrollmentStarted(
        kind=kind,
        expires_at=credential.pending_expires_at,
        authenticator=authenticator,
        recovery_codes=recovery_codes,
    )


def _clear_pending(credential: GuestCredential) -> None:
    credential.pending_password_hash = None
    credential.pending_totp_secret_encrypted = None
    credential.pending_recovery_codes_hashed = []
    credential.pending_kind = None
    credential.pending_expires_at = None


@guest_state_write("credential.enroll")
def finish_enrollment(
    session: Session, *, guest: Guest, signed_in: GuestSession, code: str
) -> tuple[EnrollmentKind, int]:
    """Make the staged change live with a code from its authenticator.

    Every other session of the guest ends, so a change made because a password
    leaked locks out whoever used it. Answers the kind and the sessions ended.
    """

    if signed_in.guest_id != guest.id:
        raise ConfirmationFailed()
    now = _now()
    credential = credential_for(session, guest.id, lock=True)
    if (
        credential is None
        or credential.pending_password_hash is None
        or credential.pending_totp_secret_encrypted is None
        or credential.pending_kind not in ("set", "changed", "reset")
        or credential.pending_expires_at is None
        or credential.pending_expires_at <= now
    ):
        raise ConfirmationFailed()
    secret = decrypt_string(credential.pending_totp_secret_encrypted)
    step = matched_totp_step(secret, code, now=now)
    kind: EnrollmentKind = credential.pending_kind  # type: ignore[assignment]
    # A kept authenticator may not accept a code it already accepted.
    replayed = (
        kind == "changed"
        and credential.last_totp_step is not None
        and step is not None
        and step <= credential.last_totp_step
    )
    if step is None or replayed:
        raise ConfirmationFailed()
    credential.password_hash = credential.pending_password_hash
    credential.totp_secret_encrypted = credential.pending_totp_secret_encrypted
    credential.recovery_codes_hashed = list(credential.pending_recovery_codes_hashed)
    credential.last_totp_step = step
    credential.confirmed_at = now
    credential.failed_attempts = 0
    credential.locked_until = None
    _clear_pending(credential)
    session.add(credential)
    return kind, revoke_sessions(session, guest.id, keep=signed_in.id)


@guest_state_write("admin.credential")
def reset_credential(session: Session, guest: Guest) -> bool:
    """Clear the guest's password and authenticator; whether there was one.

    The guest signs in by link or Google next time and may choose new ones.
    """

    credential = credential_for(session, guest.id, lock=True)
    if credential is None:
        return False
    had_password = credential.confirmed_at is not None
    session.delete(credential)
    return had_password


__all__ = [
    "RESET_WINDOW",
    "ChangeRefused",
    "ConfirmationFailed",
    "PasswordRejected",
    "credential_for",
    "credential_state",
    "finish_enrollment",
    "password_is_set",
    "password_set_for",
    "reset_credential",
    "start_enrollment",
    "verify_password_bounded",
]
