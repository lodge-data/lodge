"""What grant rules know about a guest.

Grant evaluation (``modules.permissions.data_access.evaluation``) takes a
:class:`PrincipalFacts`. For a guest, the verified claims are the latest ones
its identity provider signed (only those the app's policy lists), and the
linked records are the entities of its *verified* record links. A guest's
``facts_version`` rises whenever either changes, so recomputation can tell a
guest's grants are stale without comparing the facts themselves.

Reads here are not made as the guest: grant computation is governance work
that must see the linked record whatever the guest may read.
"""

from __future__ import annotations

import uuid

from sqlmodel import Session, col, select

from backend.models.access.guests import Guest, GuestIdentity
from backend.models.knowledge.entities import Entity
from backend.modules.guests.links import verified_record_ids
from backend.modules.permissions.data_access.evaluation import PrincipalFacts


def guest_principal_facts(
    session: Session, guest_id: uuid.UUID, project_id: uuid.UUID | None = None
) -> PrincipalFacts:
    """The facts to evaluate grant rules for one guest, in one project (or all)."""

    guest = session.get(Guest, guest_id)
    if guest is None or guest.status == "suspended":
        # A suspended or removed guest holds no grants.
        return PrincipalFacts(kind="guest", principal_id=str(guest_id))
    claims: dict = {}
    for identity in session.exec(
        select(GuestIdentity)
        .where(col(GuestIdentity.guest_id) == guest_id)
        .order_by(col(GuestIdentity.last_sign_in_at).asc().nulls_first(), col(GuestIdentity.id))
    ):
        claims.update(identity.claims)
    records = []
    for _project, entity_id in verified_record_ids(session, guest_id, project_id):
        entity = session.get(Entity, entity_id)
        if entity is None or entity.archived_at is not None:
            continue
        records.append(
            {
                "id": str(entity.id),
                "asset_kind": "entity",
                "entity_type": entity.entity_type,
                "canonical_name": entity.canonical_name,
                "properties": dict(entity.properties or {}),
            }
        )
    return PrincipalFacts(
        kind="guest",
        principal_id=str(guest_id),
        verified_claims=claims,
        linked_records=tuple(records),
    )


__all__ = ["guest_principal_facts"]
