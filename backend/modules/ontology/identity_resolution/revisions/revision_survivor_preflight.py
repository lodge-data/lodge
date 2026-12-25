"""Refuse to activate a draft whose merge lost its survivor.

``entity_graph_revision_memberships.canonical_entity_id`` is
``ON DELETE SET NULL``. A draft revision is not active, so its survivor can be
hard-deleted (through ``tombstone_entities``) after the draft was compiled, and
the draft's membership is left merged with no canonical. Reads drop such a row,
so activating the draft would silently undo the merge. Activation refuses
instead, before it writes anything.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.identity_resolution import EntityGraphRevision
from backend.modules.ontology.identity_resolution.types import IdentityResolutionError

_SHOWN = 10

# One query on the revision_id index. The window count is taken before LIMIT,
# so the total is exact while only a readable few ids come back.
_ORPHANED_SQL = text(
    f"""
    SELECT member_entity_id, count(*) OVER () AS total
    FROM entity_graph_revision_memberships
    WHERE revision_id = :revision_id
      AND membership_status = 'merged'
      AND canonical_entity_id IS NULL
    ORDER BY member_entity_id
    LIMIT {_SHOWN}
    """
)


def assert_merge_survivors_exist(session: Session, *, revision: EntityGraphRevision) -> None:
    """Raise ``IdentityResolutionError`` naming members whose survivor was deleted."""

    rows = session.execute(_ORPHANED_SQL, {"revision_id": revision.id}).all()
    if not rows:
        return
    total = int(rows[0].total)
    shown = ", ".join(str(row.member_entity_id) for row in rows)
    more = f" and {total - len(rows)} more" if total > len(rows) else ""
    raise IdentityResolutionError(
        f"revision {revision.id} merges {total} member(s) into entities that were deleted "
        f"after the draft was compiled (members: {shown}{more}). Recompile the revision "
        "so its merges name entities that still exist."
    )


__all__ = ["assert_merge_survivors_exist"]
