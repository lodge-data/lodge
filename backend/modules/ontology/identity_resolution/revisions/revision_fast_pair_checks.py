"""Revision state predicates for disjoint-pair revision fast paths."""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlmodel import Session


def revision_has_table_memberships(
    session: Session,
    *,
    revision_id: uuid.UUID,
) -> bool:
    row = session.execute(
        text(
            """
            SELECT 1
            FROM entity_graph_revision_memberships
            WHERE revision_id = :revision_id
            LIMIT 1
            """
        ),
        {"revision_id": revision_id},
    ).first()
    return row is not None


def revision_has_no_parent_or_table_memberships(
    session: Session,
    *,
    revision_id: uuid.UUID,
) -> bool:
    row = session.execute(
        text(
            """
            SELECT revision.parent_revision_id
            FROM entity_graph_revisions revision
            WHERE revision.id = :revision_id
              AND NOT EXISTS (
                  SELECT 1
                  FROM entity_graph_revision_memberships membership
                  WHERE membership.revision_id = revision.id
                  LIMIT 1
              )
            """
        ),
        {"revision_id": revision_id},
    ).first()
    return row is not None and row.parent_revision_id is None


__all__ = [
    "revision_has_no_parent_or_table_memberships",
    "revision_has_table_memberships",
]
