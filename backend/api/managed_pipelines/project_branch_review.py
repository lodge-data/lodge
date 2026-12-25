"""Indexed review projections; merge validation belongs to the leased worker."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException
from sqlalchemy import exists, func, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import aliased
from sqlmodel import Session, col, select

from backend.api.managed_pipelines.project_branch_contracts import (
    BranchChangeSourceWritebackRead,
    ProjectBranchChangeRead,
    ProjectBranchLeftoversRead,
    ProjectBranchMergeRunRead,
    change_read,
    public_change_details,
    public_change_display_name,
)
from backend.core.db.statement_budget import is_statement_timeout
from backend.core.runtime import run_health
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchChange,
    ProjectBranchCommit,
    ProjectBranchCommitEntry,
    ProjectBranchMergeRun,
)
from backend.modules.ontology.source_writeback.ledger import (
    branch_pending_writebacks,
    source_urls_for_writebacks,
)
from backend.modules.project_branches.branch_change_merges import (
    branch_revision_id,
    change_merges,
    merged_change_clause,
)
from backend.modules.project_branches.branch_change_queries import state_clause
from backend.modules.project_branches.commit_tree import tree_subquery
from backend.modules.project_branches.main_references import bounded_statement
from backend.modules.project_branches.merge_leftover_types import MergeLeftovers
from backend.modules.project_branches.review_access import ChangeAccess
from backend.modules.project_branches.run_kind import BRANCH_RUN_KIND
from backend.modules.project_branches.stage_state import load_stage_state, staged_clause

#: The whole-view merge count's share of the page's 5s statement budget.
_MERGED_COUNT_TIMEOUT_MS = 1_500


@dataclass(frozen=True)
class ReviewChanges:
    changes: list[ProjectBranchChangeRead]
    has_more: bool
    #: Rows on this page the caller may not see; None during a name search.
    hidden: int | None
    #: Merged-away entity changes in the whole view; None when the count timed out.
    merged: int | None


def review_changes(
    session: Session,
    branch: ProjectBranch,
    access: ChangeAccess,
    *,
    limit: int,
    offset: int,
    search: str | None,
    state: str | None,
    kind: str | None,
    commit_id: uuid.UUID | None,
    merged: bool = False,
) -> ReviewChanges:
    """One page of changes the caller may see, whether more follow, and how many were hidden.

    ``merged`` keeps only the entity changes identity resolution merged away.
    """
    # A slow query must not monopolize a request thread or a connection.
    session.execute(text("SET LOCAL statement_timeout = '5s'"))
    session.execute(text("SET LOCAL lock_timeout = '1s'"))
    model: Any
    stage = load_stage_state(session, branch.id)
    revision_id = branch_revision_id(session, branch)
    if commit_id is not None:
        commit = session.get(ProjectBranchCommit, commit_id)
        if commit is None or commit.branch_id != branch.id:
            raise LookupError("Branch commit not found")
        model = aliased(ProjectBranchCommitEntry, tree_subquery(commit, name="entry"))
        view = select(model)
    else:
        model = ProjectBranchChange
        view = select(model).where(model.branch_id == branch.id)
    merged_total = _merged_count(session, model, view, revision_id)
    if commit_id is not None:
        if state and state != "committed":
            return ReviewChanges([], False, 0, merged_total)
        query = view.order_by(col(model.resource_kind), col(model.resource_id))
    else:
        query = view.where(state_clause(state, stage)) if state else view
        # Matches ix_project_branch_changes_listing exactly.
        query = query.order_by(model.resource_kind, model.display_name, model.id)
    if kind:
        query = query.where(model.resource_kind == kind)
    if search:
        query = query.where(col(model.display_name).icontains(search, autoescape=True))
    if merged:
        query = query.where(merged_change_clause(model, revision_id))
    window = access.page(query, offset=offset, limit=limit, searching=bool(search))
    merges = change_merges(session, branch, access, window.rows, revision_id)
    run_labels = _operation_run_labels(session, branch, window.rows)
    entity_ids = [row.resource_id for row in window.rows if row.resource_kind == "entity"]
    pending_writebacks = branch_pending_writebacks(
        session, project_id=branch.project_id, branch_id=branch.id, entity_ids=entity_ids
    )
    writeback_urls = source_urls_for_writebacks(
        session, [item for items in pending_writebacks.values() for item in items]
    )
    page = []
    for row in window.rows:
        override_name = (
            run_labels.get(row.resource_id) if row.resource_kind == "ontology_operation" else None
        )
        read = (
            change_read(row, stage, display_name=override_name)
            if isinstance(row, ProjectBranchChange)
            else _entry_read(row, display_name=override_name)
        )
        read.merge = merges.get(row.id)
        if row.resource_kind == "entity":
            read.source_writebacks = [
                BranchChangeSourceWritebackRead.model_validate(item).model_copy(
                    update={"location_url": writeback_urls.get(item.id)}
                )
                for item in pending_writebacks.get(row.resource_id, ())
            ]
        page.append(read)
    return ReviewChanges(page, window.has_more, window.hidden, merged_total)


def _operation_run_labels(
    session: Session, branch: ProjectBranch, rows: Sequence[Any]
) -> dict[uuid.UUID, str]:
    """Resolve readable labels for operation runs recorded with the generic fallback name."""
    run_ids = [
        row.resource_id
        for row in rows
        if row.resource_kind == "ontology_operation" and row.display_name == "Ontology Operation"
    ]
    if not run_ids:
        return {}
    stmt = (
        select(OntologyOperationRun.id, OntologyOperationTypeDefinition.display_name)
        .join(
            OntologyOperationTypeDefinition,
            col(OntologyOperationTypeDefinition.id) == col(OntologyOperationRun.operation_type_id),
        )
        .where(
            OntologyOperationRun.project_id == branch.project_id,
            OntologyOperationTypeDefinition.project_id == branch.project_id,
            col(OntologyOperationRun.id).in_(run_ids),
        )
        .execution_options(include_all_project_branches=True)
    )
    return {
        run_id: f"{type_name} (run)" for run_id, type_name in session.exec(stmt).all() if type_name
    }


def _entry_read(row: Any, *, display_name: str | None = None) -> ProjectBranchChangeRead:
    """A commit tree entry, read as the committed change it records."""
    raw_name = display_name if display_name is not None else row.display_name
    return ProjectBranchChangeRead(
        id=row.id,
        branch_id=row.branch_id,
        resource_kind=row.resource_kind,
        resource_id=row.resource_id,
        logical_resource_id=row.logical_resource_id,
        display_name=public_change_display_name(row.resource_kind, raw_name),
        change_type=row.change_type,
        state="committed",
        staged=False,
        summary=None,
        before_fingerprint=None,
        after_fingerprint=row.fingerprint,
        committed_fingerprint=row.fingerprint,
        details=public_change_details(row.details),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _merged_count(
    session: Session, model: Any, view: Any, revision_id: uuid.UUID | None
) -> int | None:
    """How many rows of ``view`` are merged-away entities, within its own budget.

    The count runs on every review page, so it gets a bounded slice of the
    page's budget. A timeout yields None, stated in the review, rather than
    fail or slow the page.
    """
    if revision_id is None:
        return 0
    statement = select(func.count()).select_from(
        view.where(merged_change_clause(model, revision_id)).subquery()
    )
    try:
        with bounded_statement(session, _MERGED_COUNT_TIMEOUT_MS):
            return int(session.exec(statement).one())
    except OperationalError as exc:
        if not is_statement_timeout(exc):
            raise
        return None


def review_availability(session: Session, branch: ProjectBranch) -> tuple[bool | None, bool | None]:
    """Bound optional hints; a timeout must not hide the page or latest commit."""
    base = col(ProjectBranchChange.branch_id) == branch.id
    # One statement gives both probes a shared budget. Even EXISTS can scan the
    # ledger after a large commit, before vacuum and planner statistics catch up.
    query = select(
        exists().where(base, staged_clause(load_stage_state(session, branch.id))),
        exists().where(
            base,
            col(ProjectBranchChange.after_fingerprint).is_distinct_from(
                ProjectBranchChange.committed_fingerprint,
            ),
        ),
    )
    previous_timeout = session.execute(text("SHOW statement_timeout")).scalar_one()
    try:
        with session.begin_nested():
            session.execute(text("SET LOCAL statement_timeout = '250ms'"))
            staged, uncommitted = session.exec(query).one()
            session.execute(
                text("SELECT set_config('statement_timeout', :timeout, true)"),
                {"timeout": previous_timeout},
            )
    except OperationalError as exc:
        if getattr(exc.orig, "pgcode", None) != "57014":
            raise
        return None, None
    return bool(staged), bool(uncommitted)


def run_read(run: ProjectBranchMergeRun, access: ChangeAccess) -> ProjectBranchMergeRunRead:
    """One projection of a branch run, health included, for every route.

    Health is computed on read rather than taken from the status column, so an
    operator refreshing at second 601 of a silent run sees ``stalled`` without
    waiting for the sweep's next tick. A run's report and error name the records
    its checks found, so they are withheld from a caller who cannot open every
    record the branch changes; status, stage and progress counts stay visible.
    """

    response = ProjectBranchMergeRunRead.model_validate(run)
    response.health = run_health(BRANCH_RUN_KIND, run)
    if access.withholds(run):
        response.report, response.error, response.verification = {}, None, None
        response.withheld = True
    return response


def leftovers_read(
    leftovers: MergeLeftovers | None, session: Session, access: ChangeAccess
) -> ProjectBranchLeftoversRead | None:
    """A merged branch's leftovers; their names only for a caller who may open them all."""

    if leftovers is None:
        return None
    response = ProjectBranchLeftoversRead.model_validate(leftovers, from_attributes=True)
    if not response.examples:
        return response
    residual = session.get(ProjectBranch, leftovers.residual_branch_id)
    if (
        residual is None
        or not ChangeAccess(session, residual, access.operation).every_change_readable()
    ):
        response.examples = []
    return response


def run_access(session: Session, run: ProjectBranchMergeRun) -> ChangeAccess:
    """The caller's view of the branch a run belongs to."""

    branch = session.get(ProjectBranch, run.branch_id)
    if branch is None or branch.project_id != run.project_id:
        raise HTTPException(status_code=404, detail="Branch run not found")
    return ChangeAccess(session, branch)


def require_visible_change(access: ChangeAccess, change_id: uuid.UUID) -> None:
    """A change whose record the caller cannot open is answered as missing."""

    change = access.session.get(ProjectBranchChange, change_id)
    if change is not None and change.branch_id == access.branch.id and access.hidden([change]):
        raise HTTPException(status_code=404, detail="branch change not found")
