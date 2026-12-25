"""Administering guests: invite, change, suspend, reinstate, remove.

Every function takes the caller's session and leaves the commit to the caller,
who records the audit event in the same transaction.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.models.access.guests import Guest, GuestGuardianship
from backend.modules.guests.identity import normalized_email
from backend.modules.guests.passwords import reset_credential
from backend.modules.guests.sessions import revoke_sessions
from backend.modules.guests.state_guard import guest_state_write


class GuestError(ValueError):
    """The change cannot be made as asked; the message says why."""


@guest_state_write("admin.guest")
def invite_guest(
    session: Session,
    *,
    email: str,
    display_name: str,
    is_minor: bool,
    created_by: uuid.UUID,
) -> Guest:
    address = normalized_email(email)
    if address is None:
        raise GuestError("Enter a valid email address.")
    name = display_name.strip()
    guest = Guest(
        email=address,
        display_name=name or address,
        status="invited",
        created_via="invite",
        is_minor=is_minor,
        created_by=created_by,
    )
    try:
        with session.begin_nested():
            session.add(guest)
            session.flush()
    except IntegrityError as exc:
        raise GuestError("A guest with that email already exists.") from exc
    return guest


@guest_state_write("admin.guest")
def update_guest(
    session: Session, guest: Guest, *, display_name: str | None, is_minor: bool | None
) -> Guest:
    if display_name is not None:
        if not display_name.strip():
            raise GuestError("A guest needs a name.")
        guest.display_name = display_name.strip()
    if is_minor is not None and is_minor != guest.is_minor:
        guest.is_minor = is_minor
    session.add(guest)
    session.flush()
    return guest


@guest_state_write("admin.guest")
def suspend_guest(session: Session, guest: Guest, *, by: uuid.UUID, reason: str | None) -> int:
    """Block the guest at once and end every session; the number ended.

    Every request also checks the guest's status, so a provider token stops
    working too, and a suspended guest cannot sign in by link or password.
    Reinstating lets them sign in again.
    """

    guest.status = "suspended"
    guest.suspended_at = datetime.now(timezone.utc)
    guest.suspended_by = by
    guest.suspended_reason = (reason or "").strip() or None
    guest.facts_version += 1
    session.add(guest)
    return revoke_sessions(session, guest.id)


def sign_out_everywhere(session: Session, guest: Guest) -> int:
    """End every session of the guest; the number ended."""
    return revoke_sessions(session, guest.id)


def reset_sign_in(session: Session, guest: Guest) -> tuple[bool, int]:
    """Clear the guest's password and authenticator and end every session.

    Answers whether there was a password, and the sessions ended. The guest
    signs in next by an emailed link or Google and may choose new ones.
    """

    had_password = reset_credential(session, guest)
    return had_password, revoke_sessions(session, guest.id)


@guest_state_write("admin.guest")
def reinstate_guest(session: Session, guest: Guest) -> Guest:
    if guest.status != "suspended":
        raise GuestError("This guest is not suspended.")
    guest.status = "active" if guest.last_sign_in_at is not None else "invited"
    guest.suspended_at = None
    guest.suspended_by = None
    guest.suspended_reason = None
    guest.facts_version += 1
    session.add(guest)
    session.flush()
    return guest


@guest_state_write("admin.guest")
def remove_guest(session: Session, guest: Guest) -> None:
    """Delete the guest, their credentials, identities, consent and links.

    Sessions end first, so a request in flight cannot outlive the delete. The
    audit event the caller writes is the durable record that it happened.
    """

    revoke_sessions(session, guest.id)
    session.delete(guest)
    session.flush()


@guest_state_write("admin.guest")
def add_guardian(
    session: Session,
    *,
    minor: Guest,
    guardian: Guest,
    relationship: str,
    created_by: uuid.UUID,
) -> GuestGuardianship:
    if not minor.is_minor:
        raise GuestError("Guardians can be added only to a guest marked as a minor.")
    if guardian.id == minor.id or guardian.is_minor:
        raise GuestError("A guardian must be a different guest who is not a minor.")
    existing = session.exec(
        select(GuestGuardianship).where(
            col(GuestGuardianship.minor_guest_id) == minor.id,
            col(GuestGuardianship.guardian_guest_id) == guardian.id,
        )
    ).first()
    if existing is not None:
        raise GuestError("That guardian is already linked to this person.")
    row = GuestGuardianship(
        tenant_id=minor.tenant_id,
        minor_guest_id=minor.id,
        guardian_guest_id=guardian.id,
        relationship=relationship,
        created_by=created_by,
    )
    session.add(row)
    session.flush()
    return row


@guest_state_write("admin.guest")
def remove_guardian(session: Session, guest: Guest, guardianship_id: uuid.UUID) -> None:
    row = session.get(GuestGuardianship, guardianship_id)
    if row is None or guest.id not in (row.minor_guest_id, row.guardian_guest_id):
        raise GuestError("That guardian link does not belong to this person.")
    session.delete(row)
    session.flush()


__all__ = [
    "GuestError",
    "add_guardian",
    "invite_guest",
    "reinstate_guest",
    "remove_guardian",
    "remove_guest",
    "reset_sign_in",
    "sign_out_everywhere",
    "suspend_guest",
    "update_guest",
]
