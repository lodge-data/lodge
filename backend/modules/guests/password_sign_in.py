"""Sign a guest in to one hosted app with email, password and authenticator code.

Every way this can fail looks the same to the caller: an address that is not a
guest of the app's tenant, a suspended guest, a guest without a password, a
locked password, a wrong password and a wrong or reused code. Each pays for the
same bcrypt checks, the password's and a full set of recovery codes', so the
answer time does not tell them apart either. The reason is kept only for the
audit log.

Sign-in may take two steps: the password with no code, answered
``code_required`` only when the password is right (as Lodge's own sign-in asks
for a code only after it), then the password again with the code. A request
with no code costs one bcrypt check on every path.

Wrong answers in a row lock the guest's password sign-in for a while
(``guest_password_failures_before_lockout``); an emailed link still works, and
signing in by it is how a guest who forgot the password resets it. The code is
a 6-digit TOTP code, accepted once (``last_totp_step``), or one of the guest's
single-use recovery codes.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Literal

from sqlmodel import Session, col, select

from backend.config import settings
from backend.core.auth.local import hash_password
from backend.core.auth.totp import (
    RECOVERY_CODE_COUNT,
    consume_recovery_code,
    hash_recovery_code,
    matched_totp_step,
)
from backend.core.connectors.security.crypto import decrypt_string
from backend.models.access.guests import Guest, GuestCredential
from backend.modules.guests.app_grants import has_app_grant
from backend.modules.guests.identity import normalized_email
from backend.modules.guests.passwords import credential_for, verify_password_bounded
from backend.modules.guests.sessions import IssuedSession, open_session
from backend.modules.guests.state_guard import guest_state_write

FailureReason = Literal[
    "unknown", "not_granted", "suspended", "no_password", "locked", "wrong", "code_required"
]


@dataclass(frozen=True)
class PasswordSignIn:
    """What happened; only ``issued`` may reach the caller."""

    issued: IssuedSession | None
    guest_id: uuid.UUID | None
    failure: FailureReason | None = None
    #: This failure locked the guest's password sign-in.
    locked_now: bool = False
    #: A recovery code was used, and how many remain.
    recovery_codes_left: int | None = None


@lru_cache(maxsize=1)
def _decoy_hash() -> str:
    """A hash nobody's password matches, checked when there is no real one."""

    return hash_password(uuid.uuid4().hex + uuid.uuid4().hex)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _guest_and_credential(
    session: Session, tenant_id: uuid.UUID, email: str
) -> tuple[Guest | None, GuestCredential | None]:
    guest = session.exec(
        select(Guest).where(col(Guest.tenant_id) == tenant_id, col(Guest.email) == email)
    ).first()
    if guest is None:
        return None, None
    return guest, credential_for(session, guest.id, lock=True)


@lru_cache(maxsize=1)
def _decoy_recovery_hash() -> str:
    """A recovery-code hash nobody's code matches, made at the real ones' cost."""

    return hash_recovery_code(uuid.uuid4().hex)


@dataclass
class _RecoveryCodes:
    recovery_codes_hashed: list[str]


def _code_matches(
    credential: GuestCredential | None, code: str, now: datetime, *, apply: bool
) -> tuple[bool, bool]:
    """Whether the code is good, and whether it was a recovery code.

    Costs the same for every caller: a recovery code is checked against a full
    set of hashes, padded with decoys, even with no credential or a wrong
    password, so the answer time cannot tell a right password or a real
    guest. Only with ``apply`` is the TOTP step recorded or the recovery code
    used up.
    """

    if code.replace(" ", "").isdigit():
        if credential is None or credential.totp_secret_encrypted is None:
            return False, False
        step = matched_totp_step(decrypt_string(credential.totp_secret_encrypted), code, now=now)
        if step is None or (
            credential.last_totp_step is not None and step <= credential.last_totp_step
        ):
            return False, False
        if apply:
            credential.last_totp_step = step
        return True, False
    decoy = _decoy_recovery_hash()
    real = list(credential.recovery_codes_hashed) if credential is not None else []
    padded = _RecoveryCodes(real + [decoy] * max(0, RECOVERY_CODE_COUNT - len(real)))
    matched = consume_recovery_code(padded, code)
    if matched and apply and credential is not None:
        credential.recovery_codes_hashed = [
            hashed for hashed in padded.recovery_codes_hashed if hashed != decoy
        ]
    return matched, True


def _record_failure(credential: GuestCredential, now: datetime) -> bool:
    """Count a wrong answer; whether it locked password sign-in."""

    credential.failed_attempts += 1
    if credential.failed_attempts < settings.guest_password_failures_before_lockout:
        return False
    credential.failed_attempts = 0
    credential.locked_until = now + timedelta(minutes=settings.guest_password_lockout_minutes)
    return True


def decoy_password_check(password: str) -> None:
    """Spend what checking a password costs, for a caller refusing before it has one.

    Keeps a refusal of an unknown address as slow as a wrong password, so timing
    does not tell who is a guest.
    """

    verify_password_bounded(password, _decoy_hash())


@guest_state_write("credential.sign_in")
def sign_in_with_password(
    session: Session,
    *,
    email: str,
    password: str,
    code: str,
    tenant_id: uuid.UUID,
    app_workspace_id: uuid.UUID,
) -> PasswordSignIn:
    """A session for the guest at ``email`` on one app, or a failure to record.

    Only a guest of ``tenant_id``, the app's tenant, is found; the caller runs
    this inside that tenant's scope. The caller commits either way: a
    failure's count must persist.
    """

    now = _now()
    address = normalized_email(email)
    guest, credential = (
        _guest_and_credential(session, tenant_id, address) if address else (None, None)
    )
    stored = (
        credential.password_hash
        if credential is not None and credential.confirmed_at is not None
        else None
    )
    password_ok = verify_password_bounded(password, stored or _decoy_hash())
    locked = (
        credential is not None
        and credential.locked_until is not None
        and credential.locked_until > now
    )
    granted = guest is not None and has_app_grant(
        session, guest_id=guest.id, app_workspace_id=app_workspace_id
    )
    open_to_try = (
        guest is not None
        and granted
        and guest.status != "suspended"
        and stored is not None
        and not locked
    )
    # Checked on every path, at one cost; see _code_matches.
    code_ok, used_recovery = _code_matches(
        credential if open_to_try else None, code, now, apply=open_to_try and password_ok
    )
    if guest is None:
        return PasswordSignIn(None, None, "unknown")
    if not granted:
        # Answered like an unknown address: nothing counts toward a lockout,
        # and no code or recovery code was spent.
        return PasswordSignIn(None, guest.id, "not_granted")
    if guest.status == "suspended":
        return PasswordSignIn(None, guest.id, "suspended")
    if stored is None or credential is None:
        return PasswordSignIn(None, guest.id, "no_password")
    if locked:
        return PasswordSignIn(None, guest.id, "locked")
    if password_ok and not code.strip():
        # The password step of a two-step sign-in: asked for a code only now,
        # so a guest who knows the password is not counted as failing.
        return PasswordSignIn(None, guest.id, "code_required")
    if not (password_ok and code_ok):
        locked = _record_failure(credential, now)
        session.add(credential)
        return PasswordSignIn(None, guest.id, "wrong", locked_now=locked)
    credential.failed_attempts = 0
    credential.locked_until = None
    session.add(credential)
    guest.status = "active"
    guest.last_sign_in_at = now
    session.add(guest)
    issued = open_session(
        session, guest=guest, app_workspace_id=app_workspace_id, method="password", now=now
    )
    return PasswordSignIn(
        issued,
        guest.id,
        recovery_codes_left=len(credential.recovery_codes_hashed) if used_recovery else None,
    )


__all__ = ["PasswordSignIn", "decoy_password_check", "sign_in_with_password"]
