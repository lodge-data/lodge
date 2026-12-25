"""The record that represents a person, and when a link counts.

A link says "this guest is that Athlete". Linked-record grant rules follow
relationships from the linked record, so a wrong link hands one person another
person's data. A link therefore has two states:

* ``pending``: staff chose the record and named the identifier that ties it to
  the person (their email). Nothing reads it yet.
* ``verified``: the person proved the identifier, by using the emailed link
  that reached that mailbox or by signing in with a provider that vouches for
  it, or staff attested it by hand (recorded as such).

:func:`verified_record_ids` is what a grant evaluation reads.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlmodel import Session, col, select

from backend.models.access.guests import Guest, PrincipalRecordLink
from backend.modules.guests.state_guard import guest_state_write

EMAIL_IDENTIFIER = "email"


class LinkError(ValueError):
    """The link cannot be made as asked."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def links_for(session: Session, guest_id: uuid.UUID) -> list[PrincipalRecordLink]:
    return list(
        session.exec(
            select(PrincipalRecordLink)
            .where(
                col(PrincipalRecordLink.principal_kind) == "guest",
                col(PrincipalRecordLink.principal_id) == str(guest_id),
            )
            .order_by(col(PrincipalRecordLink.created_at), col(PrincipalRecordLink.id))
        ).all()
    )


def verified_record_ids(
    session: Session, guest_id: uuid.UUID, project_id: uuid.UUID | None = None
) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """``(project_id, entity_id)`` of every verified link of the guest."""

    query = select(PrincipalRecordLink.project_id, PrincipalRecordLink.entity_id).where(
        col(PrincipalRecordLink.principal_kind) == "guest",
        col(PrincipalRecordLink.principal_id) == str(guest_id),
        col(PrincipalRecordLink.status) == "verified",
    )
    if project_id is not None:
        query = query.where(col(PrincipalRecordLink.project_id) == project_id)
    return [(row[0], row[1]) for row in session.exec(query.order_by(col(PrincipalRecordLink.id)))]


@guest_state_write("admin.link")
def link_guest_to_record(
    session: Session,
    *,
    guest: Guest,
    project_id: uuid.UUID,
    entity_id: uuid.UUID,
    identifier: str | None,
    linked_by: uuid.UUID,
    attest: bool,
) -> PrincipalRecordLink:
    """Link a guest to the record that represents them.

    ``identifier`` is the email that ties them to the record, defaulting to the
    guest's own address. The link is verified at once when the guest already
    proved that address (an active guest whose mailbox is on file) or when
    ``attest`` is set (staff vouch for it). Otherwise it stays pending until the
    guest signs in.
    """

    from backend.modules.guests.identity import normalized_email

    value = normalized_email(identifier) if identifier else guest.email
    if value is None:
        raise LinkError("Name the email that ties this person to the record.")
    existing = session.exec(
        select(PrincipalRecordLink).where(
            col(PrincipalRecordLink.project_id) == project_id,
            col(PrincipalRecordLink.principal_kind) == "guest",
            col(PrincipalRecordLink.principal_id) == str(guest.id),
            col(PrincipalRecordLink.entity_id) == entity_id,
        )
    ).first()
    if existing is not None:
        raise LinkError("This person is already linked to that record.")
    link = PrincipalRecordLink(
        tenant_id=guest.tenant_id,
        project_id=project_id,
        principal_kind="guest",
        principal_id=str(guest.id),
        entity_id=entity_id,
        identifier_kind=EMAIL_IDENTIFIER,
        identifier_value=value,
        linked_by=linked_by,
    )
    if attest:
        _verify(link, "staff")
    elif guest.status == "active" and guest.email == value and guest.last_sign_in_at is not None:
        _verify(link, "mailbox")
    session.add(link)
    guest.facts_version += 1
    session.add(guest)
    session.flush()
    return link


def _verify(link: PrincipalRecordLink, method: str) -> None:
    link.status = "verified"
    link.verified_at = _now()
    link.verified_by = method


def verify_pending_links(session: Session, guest: Guest, *, identifier: str, method: str) -> int:
    """Verify the guest's pending links that name ``identifier``; the count verified."""

    pending = session.exec(
        select(PrincipalRecordLink).where(
            col(PrincipalRecordLink.principal_kind) == "guest",
            col(PrincipalRecordLink.principal_id) == str(guest.id),
            col(PrincipalRecordLink.status) == "pending",
            col(PrincipalRecordLink.identifier_kind) == EMAIL_IDENTIFIER,
            col(PrincipalRecordLink.identifier_value) == identifier,
        )
    ).all()
    for link in pending:
        _verify(link, method)
        session.add(link)
    return len(pending)


@guest_state_write("admin.link")
def unlink(session: Session, *, guest: Guest, link_id: uuid.UUID) -> None:
    link = session.get(PrincipalRecordLink, link_id)
    if link is None or link.principal_kind != "guest" or link.principal_id != str(guest.id):
        raise LinkError("That link does not belong to this person.")
    session.delete(link)
    guest.facts_version += 1
    session.add(guest)
    session.flush()


__all__ = [
    "EMAIL_IDENTIFIER",
    "LinkError",
    "link_guest_to_record",
    "links_for",
    "unlink",
    "verified_record_ids",
    "verify_pending_links",
]
