"""What an invited guest will hold the moment they first sign in.

An invited guest has no access of their own yet: nothing is written for a
guest until their first sign-in makes them active. Viewing one as they are
would show an empty app, while the reason to view them is to check what they
will see before the sign-in link is sent. So a view of an invited guest is
built from the facts that first sign-in gives them, through the same grant
rules every principal goes through:

* every link already verified (staff attested it, or it was proved earlier);
* every pending link that names the guest's own email, since signing in with
  the emailed link proves that mailbox and verifies those links
  (``backend.modules.guests.links.verify_pending_links``);
* the claims verified for them so far.

An active guest is viewed from their own stored access, and a suspended one
cannot sign in, so neither is projected.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.models.access.guests import Guest
from backend.modules.assets.types import AssetKind
from backend.modules.guests.links import EMAIL_IDENTIFIER
from backend.modules.permissions.data_access.evaluation import PrincipalFacts
from backend.modules.permissions.data_access.principal_facts import verified_claims
from backend.modules.permissions.data_access.record_source import records_by_id
from backend.modules.permissions.view_as.subjects import Subject

# Links that count once the guest signs in, for ``:project``, ``:guest`` and ``:email``.
FIRST_SIGN_IN_LINK = (
    "l.project_id = :project AND l.principal_kind = 'guest' AND l.principal_id = :guest "
    "AND (l.status = 'verified' OR (l.status = 'pending' "
    f"AND l.identifier_kind = '{EMAIL_IDENTIFIER}' AND l.identifier_value = :email))"
)


def invited_guest(session: Session, subject: Subject) -> Guest | None:
    """The guest ``subject`` views when that guest has not signed in yet."""
    if subject.kind != "guest" or subject.subject_id is None:
        return None
    guest = session.get(Guest, uuid.UUID(str(subject.subject_id)))
    return guest if guest is not None and guest.status == "invited" else None


def first_sign_in_entity_ids(
    session: Session, project_id: uuid.UUID, guest: Guest
) -> list[uuid.UUID]:
    """The records linked to ``guest`` in the project once they first sign in, in id order."""
    return list(
        session.execute(
            text(
                f"SELECT DISTINCT l.entity_id FROM principal_record_links l "
                f"WHERE {FIRST_SIGN_IN_LINK} ORDER BY l.entity_id"
            ),
            {"project": project_id, "guest": str(guest.id), "email": guest.email},
        ).scalars()
    )


def first_sign_in_facts(session: Session, project_id: uuid.UUID, guest: Guest) -> PrincipalFacts:
    """The facts ``guest`` will have in the project when they first sign in."""
    return PrincipalFacts(
        kind="guest",
        principal_id=str(guest.id),
        verified_claims=verified_claims(session, "guest", str(guest.id)),
        linked_records=tuple(
            records_by_id(
                session,
                project_id,
                AssetKind.ENTITY,
                first_sign_in_entity_ids(session, project_id, guest),
            )
        ),
    )


def linked_guests(
    session: Session, project_id: uuid.UUID, tenant_id: uuid.UUID | None
) -> list[dict[str, Any]]:
    """Every invited or active guest linked to a record in the project, by name.

    Each comes with the names of the records their view reads: an active
    guest's verified links, and an invited guest's links once they first sign
    in. A suspended guest cannot sign in, so is not listed.
    """
    rows = session.execute(
        text(
            "SELECT g.id, coalesce(nullif(g.display_name, ''), g.email) AS name, g.status, "
            "array_agg(DISTINCT e.canonical_name ORDER BY e.canonical_name) AS records "
            "FROM guests g JOIN principal_record_links l ON l.principal_kind = 'guest' "
            "AND l.principal_id = g.id::text AND l.project_id = :project "
            "AND (l.status = 'verified' OR (g.status = 'invited' AND l.status = 'pending' "
            f"AND l.identifier_kind = '{EMAIL_IDENTIFIER}' AND l.identifier_value = g.email)) "
            "JOIN entities e ON e.id = l.entity_id AND e.archived_at IS NULL "
            "WHERE g.status IN ('invited', 'active') AND g.tenant_id IS NOT DISTINCT FROM :tenant "
            "GROUP BY g.id, name, g.status ORDER BY name, g.id"
        ),
        {"project": project_id, "tenant": tenant_id},
    ).all()
    return [
        {"id": str(guest_id), "name": name, "status": status, "records": list(records)}
        for guest_id, name, status, records in rows
    ]


__all__ = [
    "FIRST_SIGN_IN_LINK",
    "first_sign_in_entity_ids",
    "first_sign_in_facts",
    "invited_guest",
    "linked_guests",
]
