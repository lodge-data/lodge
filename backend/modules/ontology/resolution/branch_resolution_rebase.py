"""Rebase a branch's identity resolution onto Main's current revision.

A branch's resolution is a chain of branch revisions that descends from the
revision Main had active when the branch first resolved. Merge carries it only
as a fast-forward (``merge_graph_revisions``): when Main has resolved again
since, or a repair on the branch restated the graph without a parent, the
chain no longer meets Main's active revision and readiness refuses the merge.

The rebase is git's: replay the branch's work on top of the new base. The new
revision's parent is Main's active revision, so every merge Main holds is kept
by construction and nothing Main decided is restated from the branch's view.
On top of it the rebase applies the accepted decisions the branch's head holds
and Main's does not -- the branch's own merges, plus any Main decision the
branch applied that Main's graph never did. The replay honors cannot-links, so
a merge Main has since ruled out is blocked and recorded, not forced. The
result is activated on the branch, which then merges as a fast-forward.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import owned_by_clause
from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_CANCELLING,
    RESOLUTION_RUN_QUEUED,
    RESOLUTION_RUN_RUNNING,
    EntityGraphRevision,
    EntityResolutionRun,
)
from backend.models.project_branches import ProjectBranch
from backend.modules.ontology.identity_resolution.revisions.revision_helpers import (
    lock_entity_graph_revision_project,
)
from backend.modules.ontology.identity_resolution.revisions.revisions_lifecycle_ops import (
    activate_entity_graph_revision,
)
from backend.modules.ontology.resolution.decision_errors import InvalidResolutionDecisionError
from backend.modules.ontology.resolution.decision_repair import (
    accepted_pair_decisions,
    compile_replay_revision,
    create_queued_graph_repair_run,
    decision_endpoint_ids,
    join_pair_held,
    revision_canonicals_table,
    shown_decision_ids,
    stage_revision_canonicals,
    unheld_decision_count,
)
from backend.modules.ontology.resolution.decision_repair_replay import (
    ReplayScope,
    branch_visible_decisions,
)

if TYPE_CHECKING:
    from backend.modules.project_branches.merge_graph_revisions import GraphRevisionChain

BRANCH_REBASE_JOB_KIND = "branch_resolution_rebase"
BRANCH_REBASE_SOURCE_KIND = "branch_rebase"
REBASED_FROM_METADATA_KEY = "rebased_from_revision_id"
REBASED_ONTO_METADATA_KEY = "rebased_onto_revision_id"

_HEAD_CANONICALS = "tmp_branch_rebase_head_canonicals"
_BASE_CANONICALS = "tmp_branch_rebase_base_canonicals"
_ACTIVE_RUN_STATUSES = (RESOLUTION_RUN_QUEUED, RESOLUTION_RUN_RUNNING, RESOLUTION_RUN_CANCELLING)


@dataclass(frozen=True)
class BranchResolutionRebase:
    revision: EntityGraphRevision
    rebased_from_revision_id: uuid.UUID
    rebased_onto_revision_id: uuid.UUID
    replayed_decision_count: int


def create_queued_branch_rebase_run(
    session: Session,
    *,
    branch: ProjectBranch,
    actor_id: uuid.UUID | None,
) -> EntityResolutionRun:
    """Validate the request and persist an idempotent queued rebase run.

    Call in the branch's scope, so the run is the branch's. Refuses when the
    branch's resolution already builds on Main's, or there is nothing to
    rebase onto.
    """

    _rebasable_chain(session, branch)
    for run in session.exec(
        select(EntityResolutionRun)
        .where(col(EntityResolutionRun.project_id) == branch.project_id)
        .where(owned_by_clause(EntityResolutionRun, branch.id))
        .where(col(EntityResolutionRun.status).in_(_ACTIVE_RUN_STATUSES))
    ).all():
        requested = dict((run.metadata_json or {}).get("requested") or {})
        if requested.get("job_kind") == BRANCH_REBASE_JOB_KIND:
            return run
    contract_run = _contract_run(session, branch)
    return create_queued_graph_repair_run(
        session,
        tenant_id=branch.tenant_id,
        project_id=branch.project_id,
        entity_type_name=contract_run.entity_type_name,
        source_run=contract_run,
        actor_id=actor_id,
        requested={"job_kind": BRANCH_REBASE_JOB_KIND},
    )


def rebase_branch_resolution(
    session: Session,
    *,
    branch: ProjectBranch,
    actor_id: uuid.UUID | None,
    checkpoint: Callable[[], None] | None = None,
) -> BranchResolutionRebase:
    """Compile and activate the branch's resolution on Main's active revision."""

    lock_entity_graph_revision_project(
        session, tenant_id=branch.tenant_id, project_id=branch.project_id
    )
    head_id, base = _rebasable_chain(session, branch)
    delta_ids = branch_only_decision_ids(
        session,
        project_id=branch.project_id,
        tenant_id=branch.tenant_id,
        head_revision_id=head_id,
        base_revision_id=base.id,
    )
    revision = compile_replay_revision(
        session,
        scope=ReplayScope(
            project_id=branch.project_id,
            tenant_id=branch.tenant_id,
            governing_run_id=None,
        ),
        previous_revision=base,
        source_decision_ids=delta_ids,
        actor_id=actor_id,
        label=f"Rebase branch resolution onto revision {base.revision_number}",
        source_kind=BRANCH_REBASE_SOURCE_KIND,
        metadata={
            REBASED_FROM_METADATA_KEY: str(head_id),
            REBASED_ONTO_METADATA_KEY: str(base.id),
        },
        checkpoint=checkpoint,
        inherit_previous=True,
        # Every source is a merge the branch's graph already holds, applied
        # and evidence-checked when the branch accepted it.
        newly_applied_decision_ids=(),
        on_blocked=_refuse_blocked,
    )
    unheld = unheld_decision_count(session, revision_id=revision.id, decision_ids=delta_ids)
    if unheld:
        raise InvalidResolutionDecisionError(
            f"the rebased resolution does not hold {unheld} of the branch's merges; "
            "nothing was changed"
        )
    activate_entity_graph_revision(
        session,
        revision_id=revision.id,
        tenant_id=branch.tenant_id,
        actor_id=actor_id,
    )
    return BranchResolutionRebase(
        revision=revision,
        rebased_from_revision_id=head_id,
        rebased_onto_revision_id=base.id,
        replayed_decision_count=len(delta_ids),
    )


def branch_only_decision_ids(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    head_revision_id: uuid.UUID,
    base_revision_id: uuid.UUID,
) -> list[uuid.UUID]:
    """Accepted branch-visible decisions the head's graph holds and the base's does not."""

    decisions = branch_visible_decisions(
        accepted_pair_decisions(project_id=project_id, tenant_id=tenant_id)
    ).subquery()
    endpoints = decision_endpoint_ids(
        session, col(EntityResolutionDecision.id).in_(select(decisions.c.id))
    )
    # Only the decisions' entities are read, so stage only them.
    for table_name, revision_id in (
        (_HEAD_CANONICALS, head_revision_id),
        (_BASE_CANONICALS, base_revision_id),
    ):
        stage_revision_canonicals(
            session,
            revision_id=revision_id,
            table_name=table_name,
            member_entity_ids=endpoints,
        )
    stmt = accepted_pair_decisions(project_id=project_id, tenant_id=tenant_id).where(
        col(EntityResolutionDecision.source_entity_id)
        != col(EntityResolutionDecision.candidate_entity_id)
    )
    stmt, head_holds = join_pair_held(
        stmt, revision_canonicals_table(_HEAD_CANONICALS), prefix="head"
    )
    stmt, base_holds = join_pair_held(
        stmt, revision_canonicals_table(_BASE_CANONICALS), prefix="base"
    )
    return list(session.exec(branch_visible_decisions(stmt.where(head_holds, ~base_holds))).all())


def _refuse_blocked(blocked: list[uuid.UUID]) -> None:
    raise InvalidResolutionDecisionError(
        f"{len(blocked)} of the branch's merges are ruled distinct on Main "
        f"(decisions {shown_decision_ids(blocked)}); settle them on Main "
        "or repair them on the branch, then rebase. Nothing was changed."
    )


def _rebasable_chain(
    session: Session, branch: ProjectBranch
) -> tuple[uuid.UUID, EntityGraphRevision]:
    """The branch head and Main's active revision, when a rebase can join them."""

    if current_project_branch_id() != branch.id:
        raise InvalidResolutionDecisionError(
            "a branch resolution rebase runs in that branch's scope"
        )
    # A merging or deleting branch is moving its revisions; rebasing then would
    # activate a revision the merge never checked.
    if branch.status != "active":
        raise InvalidResolutionDecisionError(
            f"the branch is {branch.status}; only an active branch's resolution can be rebased"
        )
    chain = _branch_chain(session, branch)
    if chain.head is None:
        raise InvalidResolutionDecisionError("the branch has not run identity resolution")
    if chain.base is None:
        raise InvalidResolutionDecisionError("Main has no identity resolution to rebase onto")
    if chain.fast_forward:
        raise InvalidResolutionDecisionError(
            "the branch's identity resolution already builds on Main's current revision"
        )
    base = session.get(EntityGraphRevision, chain.base)
    if base is None:
        raise InvalidResolutionDecisionError("Main's active revision no longer exists")
    return chain.head, base


def _branch_chain(session: Session, branch: ProjectBranch) -> GraphRevisionChain:
    # Imported here: project_branches builds on ontology, not the reverse.
    from backend.modules.project_branches.merge_graph_revisions import graph_revision_chain

    return graph_revision_chain(session, branch)


def _contract_run(session: Session, branch: ProjectBranch) -> EntityResolutionRun:
    """The branch's latest resolution run, else Main's: the rebase run's contract."""

    for branch_id in (branch.id, None):
        stmt = (
            select(EntityResolutionRun)
            .where(col(EntityResolutionRun.project_id) == branch.project_id)
            .where(owned_by_clause(EntityResolutionRun, branch_id))
            .order_by(col(EntityResolutionRun.created_at).desc())
            .limit(1)
            .execution_options(include_all_project_branches=True)
        )
        run = session.exec(stmt).first()
        if run is not None:
            return run
    raise InvalidResolutionDecisionError("the project has no resolution run to attribute")


__all__ = [
    "BRANCH_REBASE_JOB_KIND",
    "BRANCH_REBASE_SOURCE_KIND",
    "REBASED_FROM_METADATA_KEY",
    "REBASED_ONTO_METADATA_KEY",
    "BranchResolutionRebase",
    "branch_only_decision_ids",
    "create_queued_branch_rebase_run",
    "rebase_branch_resolution",
]
