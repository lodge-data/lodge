"""Collapse a revision chain into one self-contained root revision.

Every resolution pass appends a revision to its parent, and membership
resolution walks that whole chain -- ``effective_revision_membership_cte`` is
recursive by construction. Nothing has ever collapsed it, so the walk grows one
link per pass and each pass is slower than the one before it. On the archive
project the chain reached 70 links over 253k membership rows and a single
walk ran for over an hour, which is why ``resolve_to_fixpoint`` could grind for
hours without converging: it was not stuck, it was making its own next pass
more expensive every time.

A checkpoint writes the *effective* membership set -- the answer the walk would
have computed -- directly into a new revision with no parent. The graph it
describes is identical; only the cost of reading it changes, from 70 recursive
levels to one direct select. ``_revision_has_no_effective_parent`` already
switches to that direct path, so the fast route exists and simply had nothing
to take it.

Nothing is deleted. The chain stays on disk as inactive revisions, so the audit
trail survives and any earlier revision can still be reactivated; a checkpoint
only changes which revision the graph is read from.
"""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import is_owned_by, main_owned_sql
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_INACTIVE,
    EntityGraphRevision,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.active_revision_access import (
    active_entity_graph_revision,
    active_entity_graph_revision_pointer,
)
from backend.modules.ontology.identity_resolution.revisions.revision_helpers import (
    _next_revision_number,
    lock_entity_graph_revision_project,
)
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)
from backend.modules.ontology.identity_resolution.revisions.survivor_elections import (
    carry_forward_elections,
)
from backend.modules.ontology.identity_resolution.types import IdentityResolutionError

# Depth 70 was pathological on a large graph; depth 26 was not. The bar sits
# between them, nearer the observed-good end. It is deliberately not lower: a checkpoint is not
# just the materialize but also a forced activation, which re-runs the read model, relationship
# integrity and projection invalidation -- on a graph large enough for chain depth to matter,
# that activation likely dominates. The walk-cost-versus-depth curve has not been measured, so
# this is a bound chosen from two observed points rather than a tuned optimum.
REVISION_CHAIN_CHECKPOINT_DEPTH = 32
CHECKPOINT_SOURCE_KIND = "checkpoint"

# Only a cycle guard, never a real bound: chains reach tens, not thousands.
_MAX_CHAIN_WALK = 10_000

# The walk resolves each member to one canonical entity; that resolved set is
# exactly what the checkpoint stores, so the two are interchangeable by
# construction rather than by coincidence.
# C2 scoping: the shared walk filters only on membership_status, and the
# membership table holds a Main row and a branch overlay row for the same
# (revision_id, member_entity_id) -- the unique key includes project_branch_id
# with NULLS NOT DISTINCT. Unscoped, row_number() picks between them with no
# tiebreaker and the winner is written as a permanent row. Tolerable in a read;
# not in a write that becomes the project's active graph.
# A branch chain continues into the Main revisions it forked from, whose rows are
# Main's. A checkpoint has no parent to inherit them from, so a branch reads both
# owners and its own row wins. On Main the branch is NULL and only Main's rows match.
_MEMBERSHIP_TABLE = "entity_graph_revision_memberships"
_VISIBLE_MEMBERSHIP_SQL = f"""
    membership.project_id = :project_id
    AND membership.tenant_id IS NOT DISTINCT FROM :tenant_id
    AND (
        membership.project_branch_id = CAST(:project_branch_id AS uuid)
        OR (
            {main_owned_sql("membership", table=_MEMBERSHIP_TABLE)}
            AND NOT EXISTS (
                SELECT 1
                FROM {_MEMBERSHIP_TABLE} own
                WHERE own.revision_id = membership.revision_id
                  AND own.member_entity_id = membership.member_entity_id
                  AND own.project_branch_id = CAST(:project_branch_id AS uuid)
            )
        )
    )
"""
_MATERIALIZE_SQL = f"""
WITH RECURSIVE {
    effective_revision_membership_cte(
        revision_param="source_revision_id",
        member_entity_filter_sql=_VISIBLE_MEMBERSHIP_SQL,
    )
}
INSERT INTO entity_graph_revision_memberships (
    id, tenant_id, created_at, updated_at, project_id, project_branch_id,
    revision_id, canonical_entity_id, member_entity_id, membership_status,
    source_decision_id, entity_snapshot
)
SELECT
    gen_random_uuid(), :tenant_id, now(), now(), :project_id, :project_branch_id,
    :revision_id, effective.canonical_entity_id, effective.member_entity_id,
    effective.membership_status,
    -- Provenance travels with the merge. Dropping it here would strand every
    -- decision that produced these memberships.
    effective.source_decision_id, '{{}}'::jsonb
FROM effective_revision_memberships effective
"""


def entity_graph_revision_chain_depth(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> int:
    """How many revisions a membership read has to walk.

    Recurses over ``entity_graph_revisions`` alone and never touches
    memberships: the point is to decide whether the expensive walk is worth
    avoiding, so the probe must not itself pay for it. The revisions table is
    tiny -- 81 rows on that archive against 253k membership rows.
    """

    head = active_entity_graph_revision_pointer(session, project_id=project_id)
    if head is None:
        return 0
    depth = session.execute(
        text(
            """
            WITH RECURSIVE chain AS (
                SELECT id, parent_revision_id, 1 AS depth
                FROM entity_graph_revisions
                WHERE id = :head
                  AND tenant_id IS NOT DISTINCT FROM :tenant_id
                UNION ALL
                SELECT parent.id, parent.parent_revision_id, chain.depth + 1
                FROM entity_graph_revisions parent
                JOIN chain ON parent.id = chain.parent_revision_id
                -- parent_revision_id is ON DELETE SET NULL with no cycle
                -- constraint, and this runs unattended: a loop would spin
                -- forever holding a connection.
                WHERE chain.depth < :max_depth
            )
            SELECT COALESCE(max(depth), 0) FROM chain
            """
        ),
        {
            "head": head,
            "tenant_id": tenant_id,
            "max_depth": _MAX_CHAIN_WALK,
        },
    ).scalar()
    return int(depth or 0)


def create_checkpoint_entity_graph_revision(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    actor_id: uuid.UUID | None = None,
    label: str | None = None,
) -> EntityGraphRevision:
    """Materialize the active revision's effective memberships as a new root.

    Returned inactive. Activation is the caller's to perform through the normal
    path, so a checkpoint faces the same integrity gates as any other revision
    rather than a privileged shortcut of its own.
    """

    lock_entity_graph_revision_project(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
    )
    project = session.get(Project, project_id)
    if project is None:
        raise IdentityResolutionError("project not found")
    # The pointer, not status='active': a status lookup also returns branch
    # revisions through the read overlay.
    if project.tenant_id != tenant_id:
        raise IdentityResolutionError("project belongs to a different tenant")
    source_revision_id = active_entity_graph_revision_pointer(session, project_id=project_id)
    if source_revision_id is None:
        raise IdentityResolutionError("project has no active entity graph revision")
    # A branch that has not activated a revision reads Main's pointer, and a
    # checkpoint of Main's revision written from the branch would restate
    # Main's graph as a branch root. The ownership check below refuses it.
    source = active_entity_graph_revision(session, project_id=project_id)
    if source is None or source.project_id != project_id:
        raise IdentityResolutionError("active entity graph revision not found")
    if source.tenant_id != tenant_id:
        raise IdentityResolutionError("active entity graph revision belongs to another tenant")
    if not is_owned_by(source, current_project_branch_id()):
        raise IdentityResolutionError("active entity graph revision is outside the branch scope")

    revision = EntityGraphRevision(
        tenant_id=tenant_id,
        project_id=project_id,
        revision_number=_next_revision_number(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
        ),
        status=GRAPH_REVISION_INACTIVE,
        parent_revision_id=None,
        label=label or "Checkpoint",
        source_kind=CHECKPOINT_SOURCE_KIND,
        created_by=actor_id,
    )
    session.add(revision)
    session.flush()

    session.execute(
        text(_MATERIALIZE_SQL),
        {
            "source_revision_id": source_revision_id,
            "revision_id": revision.id,
            "project_id": project_id,
            "tenant_id": tenant_id,
            "project_branch_id": current_project_branch_id(),
        },
    )
    # The checkpoint has no parent to inherit survivors from, and ranking them
    # again could elect differently: copy the elections the source holds.
    carry_forward_elections(session, revision=revision, source_revision_id=source_revision_id)
    membership_count = session.execute(
        text(
            """
            SELECT count(*) FROM entity_graph_revision_memberships
            WHERE revision_id = :revision_id
            """
        ),
        {"revision_id": revision.id},
    ).scalar_one()
    revision.metadata_json = {
        **dict(revision.metadata_json or {}),
        "membership_mode": "canonical_overrides",
        "membership_count": int(membership_count),
        "checkpoint_of_revision_id": str(source_revision_id),
    }
    session.add(revision)
    session.flush()
    return revision


def checkpoint_if_chain_is_deep(
    session: Session,
    *,
    activated: EntityGraphRevision,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    apply_read_model_in_transaction: bool,
) -> bool:
    """Flatten the chain after every activation, the funnel all producers share.

    Each activation appends a link, and every membership read walks the whole
    chain, so any producer left unflattened degrades without bound -- on that archive the
    chain reached depth 70 and one walk ran past an hour. Eleven call sites
    activate revisions: the fixpoint loop, admin merge and review-action import,
    decision adjudication and repair batches, run reset, the e2e plan and the
    recompile script. Checkpointing in any one of them would fix that one
    instance; a curator working a review queue one action at a time would still
    grow an unbounded chain. This is the funnel they share.

    Re-entrancy is why the source kind is checked: the checkpoint activates
    itself through this same function, and without the guard that recurses
    forever.

    Returns whether a checkpoint was taken.
    """

    # Deferred: activation calls this function, so it cannot load first.
    from backend.modules.ontology.identity_resolution.revisions.revisions_lifecycle_ops import (
        activate_entity_graph_revision,
    )

    if activated.source_kind == CHECKPOINT_SOURCE_KIND:
        return False
    depth = entity_graph_revision_chain_depth(
        session,
        project_id=activated.project_id,
        tenant_id=tenant_id,
    )
    if depth < REVISION_CHAIN_CHECKPOINT_DEPTH:
        return False
    checkpoint = create_checkpoint_entity_graph_revision(
        session,
        tenant_id=tenant_id,
        project_id=activated.project_id,
        actor_id=actor_id,
        label=f"Automatic checkpoint at chain depth {depth}",
    )
    # The checkpoint inherits the caller's commit policy: a deferred parent
    # is superseded here and the checkpoint carries the pending rewrite.
    activate_entity_graph_revision(
        session,
        revision_id=checkpoint.id,
        tenant_id=tenant_id,
        actor_id=actor_id,
        apply_read_model_in_transaction=apply_read_model_in_transaction,
    )
    return True


__all__ = [
    "CHECKPOINT_SOURCE_KIND",
    "REVISION_CHAIN_CHECKPOINT_DEPTH",
    "checkpoint_if_chain_is_deep",
    "create_checkpoint_entity_graph_revision",
    "entity_graph_revision_chain_depth",
]
