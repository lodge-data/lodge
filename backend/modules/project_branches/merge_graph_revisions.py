"""Identity resolution a branch ran, carried to Main by a layered merge.

Resolution inside a branch activates a chain of branch-labelled revisions
(``entity_graph_revisions``, with their ``entity_graph_revision_memberships``)
that descends from the revision Main had active when the branch resolved. The
branch's head is ``project_branches.active_entity_graph_revision_id``; Main's
is ``projects.active_entity_graph_revision_id``, which a branch never moves.

A merge carries the chain only as a fast-forward: when the head descends from
Main's active revision, Main simply adopts it. When Main resolved again after
the branch did, the two chains diverge and neither contains the other's
decisions, so readiness refuses the merge (``graph_revision_check``) instead of
dropping either side: the branch's resolution is rebased onto Main's current
revision (``branch_resolution_rebase``) and merges again.

The promotion reuses the layered merge's phases:

- pre-flip (``relabel_memberships``): the chain's memberships are relabelled
  to Main in committed batches through the label index. They belong to
  revisions no Main pointer names yet, so Main reads nothing new;
- flip (``flip_graph_revisions``, in the flip transaction): re-check that
  Main's active revision did not move, re-point memberships from copy-on-write
  working copies to their Main rows (the working copies stay behind), relabel
  the branch's revisions, deactivate Main's previous revision, point Main at
  the head and leave the rewrite of Main's entity rows pending (a branch
  rewrites only its own rows);
- restore (``restore_memberships``): a failed or cancelled merge relabels the
  memberships of the branch's revisions (still branch-labelled before the
  flip) back to the branch.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import main_owned_sql
from backend.models.knowledge.identity_resolution import EntityGraphRevision
from backend.models.project_branches import ProjectBranch
from backend.modules.ontology.identity_resolution.revisions.revision_helpers import (
    lock_entity_graph_revision_project,
)
from backend.modules.ontology.identity_resolution.revisions.revision_read_model import (
    mark_read_model_pending,
)
from backend.modules.ontology.identity_resolution.revisions.revision_switch import (
    deactivate_revisions,
    mark_revision_active,
)
from backend.modules.project_branches.merge_layered_plan import (
    BATCH_SIZE,
    UNSETTLED_SQL,
    LayeredState,
    uuid_array,
)
from backend.modules.project_branches.merge_layered_progress import StatementDone, rowcount
from backend.modules.project_branches.merge_layered_references import remap_revision_memberships

STAGE = "promote_graph_revisions"
#: No real chain comes near this; it only bounds a corrupt parent cycle.
_MAX_CHAIN = 10_000
_MEMBERSHIPS = "entity_graph_revision_memberships"


@dataclass(frozen=True)
class GraphRevisionChain:
    """The branch's resolution head and where its chain meets Main's.

    ``fork`` is the first revision on the head's ancestry (parent, or the
    revision a checkpoint restates) that the branch does not own; ``None``
    when the chain ends at a branch root. ``base`` is Main's active revision.
    """

    head: uuid.UUID | None
    head_number: int | None
    base: uuid.UUID | None
    base_number: int | None
    fork: uuid.UUID | None
    revisions: int

    @property
    def fast_forward(self) -> bool:
        return self.head is None or self.fork == self.base


def graph_revision_chain(session: Session, branch: ProjectBranch) -> GraphRevisionChain:
    """Read the branch's head, Main's active revision and the fork between them."""

    params = {"project": branch.project_id, "branch": branch.id}
    base = session.execute(
        text(
            "SELECT id, revision_number FROM entity_graph_revisions WHERE project_id = :project "
            f"AND {main_owned_sql(None, table='entity_graph_revisions')} AND status = 'active'"
        ),
        params,
    ).first()
    base_id, base_number = (base[0], base[1]) if base is not None else (None, None)
    # The branch's active revision: the one its pointer names, and also found
    # for a branch that resolved before branches had a pointer
    # (uq_entity_graph_revision_one_active allows one per scope).
    head = session.execute(
        text(
            "SELECT id, revision_number FROM entity_graph_revisions WHERE project_id = :project "
            "AND project_branch_id = :branch AND status = 'active'"
        ),
        params,
    ).first()
    if head is None:
        return GraphRevisionChain(None, None, base_id, base_number, None, 0)
    # One row per revision walked; the last is the fork, or a branch root.
    walked = session.execute(
        text(
            """
            WITH RECURSIVE chain AS (
                SELECT id, project_branch_id, 1 AS depth,
                       COALESCE(parent_revision_id,
                                NULLIF(metadata_json ->> 'checkpoint_of_revision_id', '')::uuid)
                           AS next_id
                FROM entity_graph_revisions WHERE id = :head
                UNION ALL
                SELECT revision.id, revision.project_branch_id, chain.depth + 1,
                       COALESCE(revision.parent_revision_id,
                                NULLIF(revision.metadata_json ->> 'checkpoint_of_revision_id',
                                       '')::uuid)
                FROM chain JOIN entity_graph_revisions revision ON revision.id = chain.next_id
                WHERE chain.project_branch_id = :branch AND chain.depth < :max_depth
            )
            SELECT id, project_branch_id FROM chain ORDER BY depth
            """
        ),
        {**params, "head": head[0], "max_depth": _MAX_CHAIN},
    ).all()
    last_id, last_label = walked[-1]
    fork = None if last_label == branch.id else last_id
    owned = sum(1 for _id, label in walked if label == branch.id)
    return GraphRevisionChain(head[0], head[1], base_id, base_number, fork, owned)


def branch_revision_ids(session: Session, branch_id: uuid.UUID) -> list[uuid.UUID]:
    return list(
        session.scalars(
            text("SELECT id FROM entity_graph_revisions WHERE project_branch_id = :branch"),
            {"branch": branch_id},
        )
    )


def _residual_canonicals(
    session: Session, branch: ProjectBranch, revisions: list[uuid.UUID]
) -> int:
    """Branch-created entities the merge leaves behind that the chain merges others into.

    Driven by the unsettled ledger, probing the chain's canonical index.
    """

    if not revisions:
        return 0
    return int(
        session.execute(
            text(
                "SELECT count(*) FROM project_branch_changes change "
                "WHERE change.branch_id = :branch AND change.resource_kind = 'entity' "
                f"AND {UNSETTLED_SQL} AND change.change_type <> 'deleted' "
                "AND change.resource_id = change.logical_resource_id "
                f"AND EXISTS (SELECT 1 FROM {_MEMBERSHIPS} membership "
                "WHERE membership.revision_id = ANY(:revisions) "
                "AND membership.canonical_entity_id = change.resource_id)"
            ).bindparams(uuid_array("revisions")),
            {"branch": branch.id, "revisions": revisions},
        ).scalar_one()
    )


def graph_revision_check(
    session: Session,
    branch: ProjectBranch,
    chain: GraphRevisionChain,
    revisions: list[uuid.UUID],
) -> dict[str, Any]:
    """Readiness: the branch's identity resolution can become Main's as it stands."""

    check: dict[str, Any] = {"name": "identity_resolution", "status": "passed"}
    if chain.head is None:
        return {**check, "detail": "The branch did not run identity resolution"}
    if not chain.fast_forward:
        return {
            **check,
            "status": "failed",
            "detail": (
                f"The branch's identity resolution (revision {chain.head_number}) does not "
                f"build on Main's current revision {chain.base_number or 'none'}: Main "
                "resolved again after the branch did, or a repair on the branch rebuilt its "
                "graph. Rebase the branch's resolution onto Main (Rebase resolution in the "
                f"branch review, or POST /api/admin/pipelines/branches/{branch.id}"
                "/resolution-rebase), then merge. Merging now would drop one "
                "side's merge decisions."
            ),
        }
    residual = _residual_canonicals(session, branch, revisions)
    if residual:
        return {
            **check,
            "status": "failed",
            "count": residual,
            "detail": (
                f"{residual} uncommitted branch entit{'y' if residual == 1 else 'ies'} "
                "absorb other entities in the branch's resolution; commit or discard them, "
                "or re-run resolution, so Main's duplicates do not resolve to an entity Main "
                "cannot see"
            ),
        }
    return {
        **check,
        "detail": (
            f"The branch's resolution ({chain.revisions} revision(s), head revision "
            f"{chain.head_number}) builds on Main's and becomes Main's"
        ),
    }


def plan_graph_revisions(
    session: Session, branch: ProjectBranch
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Readiness check and what the plan records for the batches and the flip.

    The record (None when nothing is promoted) holds the head, Main's active
    revision the flip re-checks, and the branch's revisions whose memberships
    the pre-flip stage and the restore move.
    """

    chain = graph_revision_chain(session, branch)
    revisions = branch_revision_ids(session, branch.id) if chain.head is not None else []
    check = graph_revision_check(session, branch, chain, revisions)
    if chain.head is None:
        return check, None
    return check, {
        "head": str(chain.head),
        "base": str(chain.base) if chain.base else None,
        "revisions": [str(revision_id) for revision_id in revisions],
    }


def _planned_revisions(state: LayeredState) -> list[uuid.UUID]:
    planned = state.graph_revisions or {}
    return [uuid.UUID(raw) for raw in planned.get("revisions") or []]


def _move_memberships(
    session: Session,
    revisions: list[uuid.UUID],
    *,
    source: str,
    target: uuid.UUID | None,
    params: dict[str, Any],
    done: Callable[[int], None],
) -> int:
    """Relabel the memberships of ``revisions`` matching ``source`` to ``target``, in batches.

    Keyset pages over ``(revision_id, member_entity_id)``, the unique index,
    so no batch re-reads the entries an earlier one moved.
    """

    moved = 0
    for revision_id in revisions:
        after = uuid.UUID(int=0)
        while True:
            last, rows = session.execute(
                text(
                    f"WITH page AS (SELECT member_entity_id FROM {_MEMBERSHIPS} "
                    "WHERE revision_id = :revision AND member_entity_id > :after "
                    "ORDER BY member_entity_id LIMIT :limit), "
                    f"moved AS (UPDATE {_MEMBERSHIPS} membership "
                    "SET project_branch_id = :target FROM page "
                    "WHERE membership.revision_id = :revision "
                    f"AND membership.member_entity_id = page.member_entity_id AND {source} "
                    "RETURNING 1) "
                    "SELECT (SELECT member_entity_id FROM page "
                    "ORDER BY member_entity_id DESC LIMIT 1), (SELECT count(*) FROM moved)"
                ),
                {
                    **params,
                    "revision": revision_id,
                    "after": after,
                    "target": target,
                    "limit": BATCH_SIZE,
                },
            ).one()
            if last is None:
                break
            after = last
            moved += int(rows)
            done(int(rows))
    return moved


def relabel_memberships(
    session: Session,
    branch: ProjectBranch,
    state: LayeredState,
    step: Callable[[str, int], None],
) -> int:
    """Pre-flip stage: the chain's memberships become Main's, in batches."""

    return _move_memberships(
        session,
        _planned_revisions(state),
        source="membership.project_branch_id = :branch",
        target=None,
        params={"branch": branch.id},
        done=lambda rows: step(STAGE, rows),
    )


def restore_memberships(
    session: Session, branch_id: uuid.UUID, state: LayeredState, done: Callable[[int], None]
) -> None:
    """Undo ``relabel_memberships``: the planned revisions' memberships return to the branch."""

    _move_memberships(
        session,
        _planned_revisions(state),
        source=main_owned_sql("membership", table=_MEMBERSHIPS),
        target=branch_id,
        params={},
        done=done,
    )


class GraphRevisionsDiverged(ValueError):
    """Main's identity resolution moved between readiness and the flip."""


def flip_graph_revisions(
    session: Session,
    branch: ProjectBranch,
    state: LayeredState,
    done: StatementDone,
    *,
    actor_id: uuid.UUID | None,
) -> dict[str, Any]:
    """Make the branch's head Main's active revision; part of the flip transaction.

    Runs after the flip planned its working-copy maps
    (``merge_layered_references.plan_remaps``). ``actor_id`` is the signed-in
    person merging, recorded as the activator so Main's deferred entity
    rewrite can run under their authority (``revision_read_model_sync``).
    """

    planned = state.graph_revisions
    if planned is None:
        return {}
    # Serializes with every compile and activation of the project's revisions.
    lock_entity_graph_revision_project(
        session, tenant_id=branch.tenant_id, project_id=branch.project_id
    )
    chain = graph_revision_chain(session, branch)
    if (
        chain.head is None
        or str(chain.head) != planned["head"]
        or (str(chain.base) if chain.base else None) != planned["base"]
        or not chain.fast_forward
    ):
        raise GraphRevisionsDiverged(
            "Main's identity resolution changed during the merge; re-run identity "
            "resolution on the branch and merge again"
        )
    head_id, base_id = chain.head, chain.base
    remapped = remap_revision_memberships(session, _planned_revisions(state), done)
    if base_id is not None:
        base = session.get(EntityGraphRevision, base_id)
        if base is not None:
            deactivate_revisions(session, [base], keep=head_id)
    relabelled = rowcount(
        session.execute(
            text(
                "UPDATE entity_graph_revisions SET project_branch_id = NULL "
                "WHERE project_branch_id = :branch"
            ),
            {"branch": branch.id},
        )
    )
    done("flip.graph_revisions.relabel", relabelled)
    head = session.get(EntityGraphRevision, head_id)
    if head is None:
        raise GraphRevisionsDiverged("the branch's resolution head no longer exists")
    session.refresh(head)
    # The branch rewrote only its own entity rows; Main's rows owe the
    # rewrite from Main's previous revision, which the next resolution run
    # applies in batches (``complete_pending_read_model``). Until then the
    # memberships alone resolve Main's reads.
    mark_read_model_pending(head, previous_revision_id=base_id)
    # Main's pointer, and the head's effective set rebuilt from the remapped
    # memberships (the branch persisted one naming its working copies).
    memberships = mark_revision_active(
        session, head, previous_revision_id=base_id, actor_id=actor_id
    )
    branch.active_entity_graph_revision_id = None
    session.add(branch)
    session.flush()
    done("flip.graph_revisions.activate", memberships)
    return {
        "head_revision_id": str(head_id),
        "previous_revision_id": str(base_id) if base_id else None,
        "revisions": relabelled,
        "remapped_memberships": remapped,
        "effective_memberships": memberships,
    }


__all__ = [
    "STAGE",
    "GraphRevisionChain",
    "GraphRevisionsDiverged",
    "flip_graph_revisions",
    "graph_revision_chain",
    "graph_revision_check",
    "plan_graph_revisions",
    "relabel_memberships",
    "restore_memberships",
]
