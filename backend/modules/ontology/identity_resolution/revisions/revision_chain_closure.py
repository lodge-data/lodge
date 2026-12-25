"""Re-point members of a merged canonical to the end of its merge chain.

Every reader resolves membership one hop: a member's canonical is assumed to be
live and unmerged. A revision whose effective set records ``a -> b`` while
``b -> c`` hides ``a`` (it is a member) and attributes its sources to ``b``,
which no read selects, so ``a``'s data disappears.

The component path re-points members whenever it can see them, but a writer
can merge ``b`` away without seeing ``a``: decision endpoints named a branch
working copy of ``b`` while the parent membership named the Main row, and the
merge remapped the copy back afterwards. Closing chains at
activation covers every writer, because every revision is activated before it
is read and activation persists the walk only after this step.

Each re-pointed row keeps the member's own ``source_decision_id``, exactly as
the component path does when it re-elects a member's canonical. The same
consequence follows: retracting the intermediate ``b -> c`` decision later
masks ``b`` but leaves ``a`` under ``c``; retracting ``a``'s own decision still
releases it.

A chain that cannot close is not left behind. A cycle has no terminal, and a
chain deeper than the hop cap stops short of one; either leaves a member
pointing at an archived intermediate, which is a lost id. Closure checks the
walk's own result and raises ``IdentityResolutionError``, which fails
activation (the transaction rolls back) instead of activating a revision whose
members redirect to entities that are themselves merged away.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.identity_resolution import EntityGraphRevision
from backend.modules.ontology.identity_resolution.revisions.revision_effective_store import (
    invalidate_effective_memberships,
)
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)
from backend.modules.ontology.identity_resolution.types import IdentityResolutionError

# Real merge chains are a few hops deep; the cap only bounds a malformed graph.
_MAX_CHAIN_DEPTH = 64
_UNCLOSED_EXAMPLES = 5

_CLOSE_CHAINS_SQL = f"""
WITH RECURSIVE
{
    effective_revision_membership_cte(
        revision_param="revision_id",
        chain_name="closure_revision_chain",
        membership_name="closure_members",
        include_self_overrides=True,
    )
},
closure_hops AS (
    SELECT
        member.member_entity_id,
        member.canonical_entity_id AS terminal_entity_id,
        member.source_decision_id,
        1 AS depth,
        ARRAY[member.member_entity_id, member.canonical_entity_id] AS path
    FROM closure_members member
    WHERE member.canonical_entity_id != member.member_entity_id
      -- Seed only members whose canonical is itself merged: the flat
      -- majority carries no path array through the recursion.
      AND EXISTS (
          SELECT 1 FROM closure_members merged_canonical
          WHERE merged_canonical.member_entity_id = member.canonical_entity_id
            AND merged_canonical.canonical_entity_id != merged_canonical.member_entity_id
      )
    UNION ALL
    SELECT
        hop.member_entity_id,
        next_member.canonical_entity_id,
        hop.source_decision_id,
        hop.depth + 1,
        hop.path || next_member.canonical_entity_id
    FROM closure_hops hop
    JOIN closure_members next_member
      ON next_member.member_entity_id = hop.terminal_entity_id
    WHERE next_member.canonical_entity_id != next_member.member_entity_id
      AND NOT next_member.canonical_entity_id = ANY(hop.path)
      AND hop.depth < {_MAX_CHAIN_DEPTH}
),
closure_terminal AS (
    SELECT DISTINCT ON (hop.member_entity_id)
        hop.member_entity_id,
        hop.terminal_entity_id,
        hop.source_decision_id,
        hop.depth
    FROM closure_hops hop
    -- A cycle guard or depth bound stops traversal without finding a terminal.
    -- Preserve those decisions: the last visited member is not a canonical.
    WHERE NOT EXISTS (
        SELECT 1 FROM closure_members next_member
        WHERE next_member.member_entity_id = hop.terminal_entity_id
          AND next_member.canonical_entity_id != next_member.member_entity_id
    )
    ORDER BY hop.member_entity_id, hop.depth DESC
),
closure_repointed AS (
    -- A member may already have a delta in this revision under another branch
    -- label; ON CONFLICT keys on the label too, so update every existing row
    -- for the member and insert only where the revision has none.
    UPDATE entity_graph_revision_memberships membership
    SET canonical_entity_id = terminal.terminal_entity_id, updated_at = now()
    FROM closure_terminal terminal
    WHERE terminal.depth > 1
      AND membership.revision_id = :revision_id
      AND membership.member_entity_id = terminal.member_entity_id
    RETURNING membership.member_entity_id
),
closure_inserted AS (
    INSERT INTO entity_graph_revision_memberships (
        id, tenant_id, created_at, updated_at, project_id, project_branch_id,
        revision_id, canonical_entity_id, member_entity_id, membership_status,
        source_decision_id, entity_snapshot
    )
    -- '{{}}' snapshot, as the parent-edge expansion writes for inherited rows.
    SELECT
        gen_random_uuid(), :tenant_id, now(), now(), :project_id, :project_branch_id,
        :revision_id, terminal.terminal_entity_id, terminal.member_entity_id, 'merged',
        terminal.source_decision_id, '{{}}'::jsonb
    FROM closure_terminal terminal
    WHERE terminal.depth > 1
      AND terminal.member_entity_id NOT IN (SELECT member_entity_id FROM closure_repointed)
    RETURNING member_entity_id
)
SELECT
    (SELECT count(DISTINCT member_entity_id) FROM closure_repointed)
    + (SELECT count(*) FROM closure_inserted) AS moved,
    -- Members the walk seeded that never reached a terminal: the cycle guard or
    -- the depth bound stopped them. The same pass that re-points the rest finds
    -- them, so the check costs nothing extra.
    (SELECT count(DISTINCT hop.member_entity_id) FROM closure_hops hop
     WHERE NOT EXISTS (
         SELECT 1 FROM closure_terminal terminal
         WHERE terminal.member_entity_id = hop.member_entity_id
     )) AS unresolved,
    ARRAY(
        SELECT DISTINCT hop.member_entity_id::text FROM closure_hops hop
        WHERE NOT EXISTS (
            SELECT 1 FROM closure_terminal terminal
            WHERE terminal.member_entity_id = hop.member_entity_id
        )
        ORDER BY 1 LIMIT {_UNCLOSED_EXAMPLES}
    ) AS examples
"""


def close_revision_merge_chains(session: Session, *, revision: EntityGraphRevision) -> int:
    """Write this revision's re-pointed rows; return how many members moved.

    Raises ``IdentityResolutionError`` when a member still points at a merged
    canonical afterwards (a cycle, or a chain past the hop cap).
    """

    moved, unresolved, examples = session.execute(
        text(_CLOSE_CHAINS_SQL),
        {
            "revision_id": revision.id,
            "tenant_id": revision.tenant_id,
            "project_id": revision.project_id,
            "project_branch_id": revision.project_branch_id,
        },
    ).one()
    if moved:
        # Any membership write invalidates the persisted set (the store's
        # staleness invariant); activation re-persists it after this step.
        invalidate_effective_memberships(session, revision_ids=[revision.id])
    if unresolved:
        raise IdentityResolutionError(
            f"revision {revision.id} has {unresolved} member(s) whose canonical entity is "
            "itself merged away and cannot be resolved: a merge cycle or a chain deeper than "
            f"{_MAX_CHAIN_DEPTH} hops. Activating it would strand their ids "
            f"(for example {', '.join(examples)}). Retract one decision in the cycle or merge "
            "the chain's members into its end directly."
        )
    return int(moved)


__all__ = ["close_revision_merge_chains"]
