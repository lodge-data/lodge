"""Native TOTP MFA service for local-auth users.

Issues per-user RFC 4648 base32 secrets, validates RFC 6238 6-digit
codes with a 1-step (30 second) window for clock skew, and manages
single-use recovery codes.

Cryptography: secret stored as Fernet ciphertext via the connector
crypto helper (same key as OIDC client secrets and the K03 OIDC
revisions). Recovery codes hashed with bcrypt — they're equivalent
to passwords in security weight, since presenting one bypasses the
TOTP gate entirely.

Endpoints under /auth/mfa/* live in ``backend/api/auth/mfa.py``.
"""

from __future__ import annotations

import logging
import secrets as py_secrets
import uuid
from datetime import datetime, timezone
from typing import Optional, Protocol

import bcrypt
import pyotp
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.config import settings
from backend.core.connectors.security.crypto import decrypt_string, encrypt_string
from backend.models.access.mfa import MfaCredential
from backend.models.access.users import User

logger = logging.getLogger(__name__)


# RFC 6238 sets the canonical step at 30 seconds. We accept ±1 step
# of clock skew (90s window total) — tighter than the IETF guidance
# but standard practice for non-time-critical MFA.
_TOTP_VALID_WINDOW_STEPS = 1
_TOTP_DIGITS = 6
_TOTP_PERIOD_SECONDS = 30
RECOVERY_CODE_COUNT = 10
# Each recovery code is 10 alphanumeric chars (~52 bits entropy
# at base32) — enough to resist online guessing under the auth-
# rate-limit gate.
_RECOVERY_CODE_LENGTH = 10


def _issuer_label() -> str:
    """The label TOTP authenticator apps show next to the code.

    Defaults to ``"Lodge"`` and the request hostname; per-tenant
    branding can be applied later by passing through the tenant's
    display_name when this is called from the API layer.
    """
    return getattr(settings, "frontend_url", None) or "Lodge"


def generate_secret() -> str:
    """RFC 4648 base32 secret. 160 bits of entropy (32 chars)."""
    return pyotp.random_base32()


def provisioning_uri(*, secret: str, account_email: str, issuer: str) -> str:
    """``otpauth://`` URL the user's authenticator app reads from a QR
    code. Includes the issuer (so the entry name in the app is
    "Lodge: alice@acme.com") and the digits/period parameters
    (default values, but written explicitly for forward-compat with
    apps that quote them).
    """
    return pyotp.totp.TOTP(secret).provisioning_uri(
        name=account_email,
        issuer_name=issuer,
    )


def matched_totp_step(secret: str, code: str, *, now: Optional[datetime] = None) -> Optional[int]:
    """The RFC 6238 time step a 6-digit code is valid for, or None.

    Accepts ±1 step of clock skew, comparing in constant time through pyotp. A
    caller that stores the step it accepted can refuse the same code, or an
    older one, a second time. We sanitize the input (strip spaces, drop
    non-digits) so a user who pastes "123 456" succeeds.
    """
    digits = "".join(ch for ch in code if ch.isdigit())
    if len(digits) != _TOTP_DIGITS:
        return None
    totp = pyotp.TOTP(secret, digits=_TOTP_DIGITS, interval=_TOTP_PERIOD_SECONDS)
    instant = now or datetime.now(timezone.utc)
    current = totp.timecode(instant)
    for step in range(current - _TOTP_VALID_WINDOW_STEPS, current + _TOTP_VALID_WINDOW_STEPS + 1):
        if py_secrets.compare_digest(totp.generate_otp(step), digits):
            return step
    return None


def _verify_totp_code(secret: str, code: str) -> bool:
    """6-digit TOTP verification with ±1 step of clock skew tolerance."""
    return matched_totp_step(secret, code) is not None


def generate_recovery_codes() -> list[str]:
    """Ten base32-style recovery codes. Plaintext is shown to the
    user once; only bcrypt hashes are stored.
    """
    alphabet = "ABCDEFGHIJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I confusion
    return [
        "".join(py_secrets.choice(alphabet) for _ in range(_RECOVERY_CODE_LENGTH))
        for _ in range(RECOVERY_CODE_COUNT)
    ]


def hash_recovery_code(code: str) -> str:
    return bcrypt.hashpw(code.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


class RecoveryCodeHolder(Protocol):
    """Anything that keeps bcrypt hashes of single-use recovery codes."""

    recovery_codes_hashed: list[str]


def consume_recovery_code(credential: RecoveryCodeHolder, code: str) -> bool:
    """Scan the recovery-code list for a match without early exit.

    On match, removes the consumed hash from the list (recovery codes
    are single-use). The caller is responsible for committing the
    mutation. Iterates the FULL list every time so the per-attempt
    runtime doesn't reveal which slot a code lives in (timing
    side-channel mitigation).
    """
    candidate = "".join(ch for ch in code.upper().strip() if ch.isalnum())
    if not candidate:
        return False
    matched_index: Optional[int] = None
    for idx, hashed in enumerate(credential.recovery_codes_hashed):
        if bcrypt.checkpw(candidate.encode("utf-8"), hashed.encode("utf-8")):
            # Don't break — finish scanning so the response time is
            # roughly constant across all slot positions.
            if matched_index is None:
                matched_index = idx
    if matched_index is None:
        return False
    new_list = list(credential.recovery_codes_hashed)
    new_list.pop(matched_index)
    credential.recovery_codes_hashed = new_list
    return True


def get_credential(session: Session, *, user_id: uuid.UUID) -> Optional[MfaCredential]:
    return session.scalar(select(MfaCredential).where(col(MfaCredential.user_id) == user_id))


def is_mfa_required_for(user: User, credential: Optional[MfaCredential]) -> bool:
    """Return True iff the user has a confirmed MFA credential.

    Future K06 will layer per-tenant ``require_mfa`` on top: when
    the tenant policy is True and ``credential`` is None, this
    returns True too (forcing the user into setup at next login).
    K05 ships the user-opt-in path only.
    """
    return credential is not None and credential.confirmed_at is not None


def start_enrollment(
    session: Session,
    *,
    user: User,
    issuer: Optional[str] = None,
) -> tuple[MfaCredential, str, list[str]]:
    """Create or replace the unconfirmed enrollment row.

    Returns ``(credential, plaintext_secret, plaintext_recovery_codes)``.
    The plaintext values are emitted to the user once and never again.

    If the user already has a CONFIRMED credential, raises
    :class:`AlreadyEnrolledError` — the caller surfaces 409 so the
    operator either disables-then-reenrolls or uses the recovery
    flow if the device is lost.

    If the user has an UNCONFIRMED enrollment in flight, the existing
    row is replaced (operator scanned a QR code, walked away, came
    back later — re-enrollment is the right experience).
    """
    existing = get_credential(session, user_id=user.id)
    if existing is not None and existing.confirmed_at is not None:
        raise AlreadyEnrolledError(
            "MFA is already enabled for this user. Disable it before re-enrolling."
        )

    secret = generate_secret()
    recovery_codes = generate_recovery_codes()
    encrypted_secret = encrypt_string(secret)
    hashed_codes = [hash_recovery_code(c) for c in recovery_codes]
    issuer_label = issuer or _issuer_label()

    if existing is not None:
        existing.secret_encrypted = encrypted_secret
        existing.recovery_codes_hashed = hashed_codes
        existing.confirmed_at = None
        existing.last_used_at = None
        existing.updated_at = datetime.now(timezone.utc)
        session.add(existing)
        credential = existing
    else:
        credential = MfaCredential(
            id=uuid.uuid4(),
            user_id=user.id,
            secret_encrypted=encrypted_secret,
            recovery_codes_hashed=hashed_codes,
            confirmed_at=None,
        )
        session.add(credential)
    try:
        session.commit()
    except IntegrityError:
        # Concurrent setup tab beat us to the unique-on-user_id
        # constraint. Roll back our half-finished insert and raise so
        # the caller surfaces 409 — the user retries and gets the
        # winning row's values.
        session.rollback()
        raise AlreadyEnrolledError(
            "Another MFA enrollment attempt is in flight for this user. "
            "Reload the page and try again."
        )
    session.refresh(credential)
    logger.info("MFA enrollment started for user=%s (issuer=%s)", user.id, issuer_label)
    return credential, secret, recovery_codes


def confirm_enrollment(
    session: Session,
    *,
    user: User,
    code: str,
) -> bool:
    """Verify the first 6-digit code against the in-flight enrollment
    and stamp ``confirmed_at``. Returns True on success, False on a
    bad code (the credential row is left in the unconfirmed state so
    the user can retry without re-scanning).
    """
    credential = get_credential(session, user_id=user.id)
    if credential is None or credential.confirmed_at is not None:
        return False
    secret = decrypt_string(credential.secret_encrypted)
    if not _verify_totp_code(secret, code):
        return False
    now = datetime.now(timezone.utc)
    credential.confirmed_at = now
    credential.last_used_at = now
    credential.updated_at = now
    session.add(credential)
    session.commit()
    session.refresh(credential)
    logger.info("MFA enrollment confirmed for user=%s", user.id)
    return True


def verify_login_code(
    session: Session,
    *,
    user: User,
    code: str,
) -> bool:
    """Used by the login MFA-challenge step. Accepts EITHER a 6-digit
    TOTP code OR a recovery code; returns True on success.

    On a recovery-code match the consumed code is removed from the
    user's list (single-use). The caller is responsible for issuing
    auth tokens after this returns True.
    """
    credential = get_credential(session, user_id=user.id)
    if credential is None or credential.confirmed_at is None:
        return False

    cleaned = "".join(ch for ch in code if ch.isalnum())
    # 6 digits == TOTP path; anything else is a recovery code.
    if len(cleaned) == _TOTP_DIGITS and cleaned.isdigit():
        secret = decrypt_string(credential.secret_encrypted)
        if _verify_totp_code(secret, cleaned):
            credential.last_used_at = datetime.now(timezone.utc)
            session.add(credential)
            session.commit()
            return True
        # Fall through — the user might have entered a 6-digit
        # recovery code. Bcrypt scan is expensive but the auth-rate
        # limit caps the surface area.

    if consume_recovery_code(credential, code):
        credential.last_used_at = datetime.now(timezone.utc)
        session.add(credential)
        session.commit()
        logger.info(
            "MFA login via recovery code for user=%s; %d codes remain",
            user.id,
            len(credential.recovery_codes_hashed),
        )
        return True

    return False


def disable(session: Session, *, user: User) -> bool:
    """Tear down the user's MFA credential. Returns True if a row was
    deleted, False if there was nothing to disable. The caller MUST
    re-authenticate the user (current password + valid TOTP/recovery
    code) before calling this — the API layer enforces the pre-check.
    """
    credential = get_credential(session, user_id=user.id)
    if credential is None:
        return False
    session.delete(credential)
    session.commit()
    logger.info("MFA disabled for user=%s", user.id)
    return True


class AlreadyEnrolledError(Exception):
    pass


__all__ = [
    "AlreadyEnrolledError",
    "confirm_enrollment",
    "disable",
    "generate_secret",
    "get_credential",
    "is_mfa_required_for",
    "provisioning_uri",
    "start_enrollment",
    "verify_login_code",
]
