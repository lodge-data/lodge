"""Revision membership helpers for legacy NetworkX graph analysis."""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)


def revision_membership_map(
    session: Session,
    revision_id: uuid.UUID,
) -> dict[uuid.UUID, uuid.UUID]:
    membership_cte = effective_revision_membership_cte(
        revision_param="revision_id",
        include_self_overrides=True,
    )
    rows = session.execute(
        text(
            f"""
            WITH RECURSIVE
            {membership_cte}
            SELECT canonical_entity_id, member_entity_id
            FROM effective_revision_memberships
            """
        ),
        {"revision_id": revision_id},
    )
    return {
        row.member_entity_id: row.canonical_entity_id
        for row in rows
        if row.canonical_entity_id is not None
    }


__all__ = ["revision_membership_map"]
