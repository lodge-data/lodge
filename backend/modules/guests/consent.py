"""Guardianship and consent for minors.

A minor guest reads nothing through an app until a guardian has consented, and
loses access the moment every consent is revoked. A consent row records who
agreed (a guardian guest signed in to the app, or a staff member recording a
consent given elsewhere, with their evidence), the exact statement shown, and
when. Revocation keeps the row and records who revoked and when.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.models.access.guests import Guest, GuestConsent, GuestGuardianship
from backend.modules.guests.state_guard import guest_state_write

#: What a guardian agrees to. Stored with every consent so the record stands alone.
CONSENT_STATEMENT = (
    "I am this person's parent or legal guardian. I consent to them using this "
    "organization's app, which shows them the information this organization "
    "holds about them."
)


class ConsentError(ValueError):
    """The consent cannot be recorded or revoked as asked."""


def has_active_consent(session: Session, guest_id: uuid.UUID) -> bool:
    return (
        session.exec(
            select(func.count())
            .select_from(GuestConsent)
            .where(col(GuestConsent.guest_id) == guest_id, col(GuestConsent.revoked_at).is_(None))
        ).one()
        > 0
    )


def minors_of(session: Session, guardian_id: uuid.UUID) -> list[tuple[Guest, GuestGuardianship]]:
    rows = session.exec(
        select(Guest, GuestGuardianship)
        .join(GuestGuardianship, col(GuestGuardianship.minor_guest_id) == col(Guest.id))
        .where(col(GuestGuardianship.guardian_guest_id) == guardian_id)
        .order_by(col(Guest.display_name), col(Guest.id))
    ).all()
    return [(guest, guardianship) for guest, guardianship in rows]


def is_guardian_of(session: Session, guardian_id: uuid.UUID, minor_id: uuid.UUID) -> bool:
    return (
        session.exec(
            select(func.count())
            .select_from(GuestGuardianship)
            .where(
                col(GuestGuardianship.guardian_guest_id) == guardian_id,
                col(GuestGuardianship.minor_guest_id) == minor_id,
            )
        ).one()
        > 0
    )


def _minor(session: Session, minor_id: uuid.UUID) -> Guest:
    minor = session.get(Guest, minor_id)
    if minor is None or not minor.is_minor:
        raise ConsentError("Consent applies only to a guest marked as a minor.")
    return minor


@guest_state_write("consent")
def record_guardian_consent(
    session: Session, *, guardian: Guest, minor_id: uuid.UUID
) -> GuestConsent:
    """The signed-in guardian consents for a minor they are a guardian of."""

    minor = _minor(session, minor_id)
    if guardian.status != "active" or not is_guardian_of(session, guardian.id, minor.id):
        raise ConsentError("Only a guardian of this person can consent for them.")
    return _record(session, minor, statement=CONSENT_STATEMENT, by_guest=guardian.id)


@guest_state_write("consent")
def record_staff_consent(
    session: Session, *, minor_id: uuid.UUID, staff_user_id: uuid.UUID, evidence: str
) -> GuestConsent:
    """Staff record a consent given outside the app, naming the evidence."""

    minor = _minor(session, minor_id)
    if not evidence.strip():
        raise ConsentError("Name the evidence of the consent: a form, an email, a signed page.")
    return _record(
        session,
        minor,
        statement=CONSENT_STATEMENT,
        by_user=staff_user_id,
        evidence=evidence.strip(),
    )


def _actor_identity(guest_id: uuid.UUID | None, user_id: uuid.UUID | None) -> str:
    if (guest_id is None) == (user_id is None):
        raise ConsentError("Consent needs exactly one accountable person.")
    return f"guest:{guest_id}" if guest_id else f"user:{user_id}"


def _record(
    session: Session,
    minor: Guest,
    *,
    statement: str,
    by_guest: uuid.UUID | None = None,
    by_user: uuid.UUID | None = None,
    evidence: str | None = None,
) -> GuestConsent:
    row = GuestConsent(
        tenant_id=minor.tenant_id,
        guest_id=minor.id,
        granted_by_guest_id=by_guest,
        granted_by_user_id=by_user,
        granted_by_identity=_actor_identity(by_guest, by_user),
        statement=statement,
        evidence=evidence,
        granted_at=datetime.now(timezone.utc),
    )
    session.add(row)
    session.flush()
    return row


@guest_state_write("consent")
def revoke_consent(
    session: Session,
    *,
    consent_id: uuid.UUID,
    by_guest: uuid.UUID | None = None,
    by_user: uuid.UUID | None = None,
) -> GuestConsent:
    """Revoke one consent. A guardian may revoke consents for their minors."""

    row = session.get(GuestConsent, consent_id)
    if row is None or row.revoked_at is not None:
        raise ConsentError("That consent is not active.")
    if by_guest is not None and not is_guardian_of(session, by_guest, row.guest_id):
        raise ConsentError("Only a guardian of this person can revoke consent for them.")
    row.revoked_by_identity = _actor_identity(by_guest, by_user)
    row.revoked_at = datetime.now(timezone.utc)
    row.revoked_by_guest_id = by_guest
    row.revoked_by_user_id = by_user
    session.add(row)
    session.flush()
    return row


__all__ = [
    "CONSENT_STATEMENT",
    "ConsentError",
    "has_active_consent",
    "is_guardian_of",
    "minors_of",
    "record_guardian_consent",
    "record_staff_consent",
    "revoke_consent",
]
