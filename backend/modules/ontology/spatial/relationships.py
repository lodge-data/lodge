"""Read active ontology relationships for one spatial world instant."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause
from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.site_models import SiteModelVersion
from backend.modules.ontology.entity_survivors import foldable_members_of


def active_spatial_relationships(
    session: Session,
    *,
    model: SiteModelVersion,
    entity_ids: set[uuid.UUID],
    at: datetime,
) -> list[EntityRelationship]:
    """Return complete in-scope relationships active at ``at``.

    ``entity_ids`` are presented ids. A relationship stored on a member that
    may fold onto one of them is returned as a detached copy whose endpoint is
    that survivor; the stored row keeps the member.
    """

    survivor_of = {
        member: survivor
        for survivor, members in foldable_members_of(session, canonical_ids=entity_ids).items()
        for member in members
    }
    lookup_ids = set(entity_ids) | survivor_of.keys()
    rows = list(
        session.exec(
            select(EntityRelationship)
            .where(col(EntityRelationship.project_id) == model.project_id)
            .where(col(EntityRelationship.tenant_id) == model.tenant_id)
            .where(branch_scope_clause(EntityRelationship))
            .where(col(EntityRelationship.from_entity_id).in_(lookup_ids))
            .where(col(EntityRelationship.to_entity_id).in_(lookup_ids))
            .where(
                col(EntityRelationship.valid_from).is_(None)
                | (col(EntityRelationship.valid_from) <= at)
            )
            .where(
                col(EntityRelationship.valid_to).is_(None)
                | (col(EntityRelationship.valid_to) >= at)
            )
            .order_by(col(EntityRelationship.id))
        ).all()
    )
    presented: list[EntityRelationship] = []
    for row in rows:
        from_id = survivor_of.get(row.from_entity_id, row.from_entity_id)
        to_id = survivor_of.get(row.to_entity_id, row.to_entity_id)
        if (from_id, to_id) == (row.from_entity_id, row.to_entity_id):
            presented.append(row)
            continue
        presented.append(row.model_copy(update={"from_entity_id": from_id, "to_entity_id": to_id}))
    return presented


__all__ = ["active_spatial_relationships"]
