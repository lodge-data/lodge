"""Which entities an active graph revision has folded into another entity."""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.identity_resolution import GRAPH_REVISION_ACTIVE

_FILTER_CHUNK_SIZE = 10_000

_MERGED_MEMBERS_SQL = """
WITH RECURSIVE
active_heads AS (
    SELECT id, parent_revision_id, revision_number
    FROM entity_graph_revisions
    WHERE status = :active_status
      AND project_id = ANY(CAST(:project_ids AS uuid[]))
),
revision_chain AS (
    SELECT head.id AS active_revision_id,
           head.id, head.parent_revision_id, head.revision_number
    FROM active_heads head
    WHERE NOT EXISTS (
        SELECT 1 FROM entity_graph_effective_membership_completions persisted
        WHERE persisted.revision_id = head.id
    )
    UNION ALL
    SELECT chain.active_revision_id,
           parent.id, parent.parent_revision_id, parent.revision_number
    FROM entity_graph_revisions parent
    JOIN revision_chain chain ON chain.parent_revision_id = parent.id
    -- A parent is numbered below its child; a corrupt link cannot loop the walk.
    WHERE parent.revision_number < chain.revision_number
),
ranked AS (
    SELECT chain.active_revision_id,
           membership.canonical_entity_id,
           membership.member_entity_id,
           chain.revision_number,
           row_number() OVER (
               PARTITION BY chain.active_revision_id, membership.member_entity_id
               ORDER BY chain.revision_number DESC
           ) AS row_number
    FROM entity_graph_revision_memberships membership
    JOIN revision_chain chain ON chain.id = membership.revision_id
    WHERE membership.membership_status = 'merged'
      AND membership.canonical_entity_id IS NOT NULL
      AND membership.member_entity_id = ANY(CAST(:entity_ids AS uuid[]))
),
canonical_latest AS (
    SELECT active_revision_id, canonical_entity_id,
           max(revision_number) AS revision_number
    FROM ranked
    WHERE row_number = 1
    GROUP BY active_revision_id, canonical_entity_id
),
walked AS (
    SELECT ranked.member_entity_id
    FROM ranked
    LEFT JOIN canonical_latest canonical_use
      ON canonical_use.active_revision_id = ranked.active_revision_id
     AND canonical_use.canonical_entity_id = ranked.member_entity_id
    WHERE ranked.row_number = 1
      AND ranked.canonical_entity_id != ranked.member_entity_id
      AND (
          canonical_use.revision_number IS NULL
          OR canonical_use.revision_number <= ranked.revision_number
      )
)
SELECT member_entity_id FROM walked
UNION
SELECT persisted.member_entity_id
FROM entity_graph_effective_memberships persisted
JOIN active_heads head ON head.id = persisted.revision_id
WHERE persisted.canonical_entity_id != persisted.member_entity_id
  AND persisted.member_entity_id = ANY(CAST(:entity_ids AS uuid[]))
"""

_ANY_ACTIVE_HEAD_SQL = """
SELECT EXISTS (
    SELECT 1 FROM entity_graph_revisions
    WHERE status = :active_status
      AND project_id = ANY(CAST(:project_ids AS uuid[]))
)
"""


def resolution_merged_member_ids(
    session: Session,
    *,
    project_ids: Iterable[uuid.UUID],
    entity_ids: Iterable[uuid.UUID],
) -> set[uuid.UUID]:
    """Return the subset of ``entity_ids`` merged away by an active revision.

    The read model archives these rows so readers see one canonical entity per
    merge group; only the resolution lifecycle may un-archive them. Every
    active revision of the project counts, Main's and each branch's, because
    the archive itself is not branch-scoped. The project pointer helpers are
    not used here for that reason: they resolve one revision per project.
    """

    ids = list(entity_ids)
    if not ids:
        return set()
    project_id_values = list(dict.fromkeys(project_ids))
    if not project_id_values:
        return set()
    scope = {"active_status": GRAPH_REVISION_ACTIVE, "project_ids": project_id_values}
    # Without an active head nothing is merged. The walk would still plan a
    # project-wide delta scan (and JIT-compile it) for every chunk.
    if not session.execute(text(_ANY_ACTIVE_HEAD_SQL), scope).scalar_one():
        return set()
    stmt = text(_MERGED_MEMBERS_SQL)
    merged: set[uuid.UUID] = set()
    for offset in range(0, len(ids), _FILTER_CHUNK_SIZE):
        rows = session.execute(
            stmt, {**scope, "entity_ids": ids[offset : offset + _FILTER_CHUNK_SIZE]}
        )
        merged.update(uuid.UUID(str(row[0])) for row in rows)
    return merged


__all__ = ["resolution_merged_member_ids"]
