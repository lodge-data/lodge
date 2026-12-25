"""Branch change listing, counting, summaries and staging.

Every staged predicate comes from ``stage_state``: a change's staged flag is
derived from its explicit state and the branch's stage-all watermark.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from typing import Any

from sqlalchemy import ARRAY, case, cast, func, or_
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlmodel import Session, col, select

from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.modules.project_branches.stage_state import (
    StageState,
    count_stage_flips,
    is_staged,
    load_stage_state,
    lock_stage_state,
    set_staged,
    set_staged_where,
    stage_all,
    staged_clause,
    unstage_all,
)

Change = ProjectBranchChange

# ``stage_state.change_state`` derives a change's state in Python, so any paged
# or filtered listing has to express the same derivation in SQL. Keeping the two
# in one place means a state filter can never disagree with the state a caller
# reads back off the row.
CHANGE_STATES: tuple[str, ...] = (
    "staged",
    "committed",
    "deleted",
    "modified",
    "untracked",
)


def _scalar_count(session: Session, statement: Any) -> int:
    total = session.exec(statement).one()
    return int(total if not isinstance(total, tuple) else total[0])


def state_clause(state: str, stage: StageState) -> Any:
    staged = staged_clause(stage)
    if state == "staged":
        return staged
    committed = col(Change.committed_fingerprint).is_not(None) & (
        col(Change.after_fingerprint) == col(Change.committed_fingerprint)
    )
    if state == "committed":
        return ~staged & committed
    deleted = col(Change.change_type) == "deleted"
    if state == "deleted":
        return ~staged & ~committed & deleted
    if state == "modified":
        return ~staged & ~committed & ~deleted & col(Change.committed_fingerprint).is_not(None)
    if state == "untracked":
        return ~staged & ~committed & ~deleted & col(Change.committed_fingerprint).is_(None)
    raise ValueError(f"unknown branch change state {state!r}")


def _change_filters(
    branch: ProjectBranch,
    stage: StageState,
    *,
    kinds: Sequence[str] | None,
    states: Sequence[str] | None,
    staged: bool | None,
    search: str | None,
) -> list[Any]:
    clauses: list[Any] = [Change.branch_id == branch.id]
    if kinds:
        clauses.append(col(Change.resource_kind).in_(list(kinds)))
    if states:
        clauses.append(or_(*[state_clause(state, stage) for state in states]))
    if staged is not None:
        clauses.append(staged_clause(stage) if staged else ~staged_clause(stage))
    if search:
        clauses.append(col(Change.display_name).icontains(search, autoescape=True))
    return clauses


def branch_changes_query(
    session: Session,
    branch: ProjectBranch,
    *,
    kinds: Sequence[str] | None = None,
    states: Sequence[str] | None = None,
    staged: bool | None = None,
    search: str | None = None,
) -> Any:
    """The branch's matching changes in review order, as one unbounded statement."""
    stage = load_stage_state(session, branch.id)
    filters = _change_filters(
        branch, stage, kinds=kinds, states=states, staged=staged, search=search
    )
    # ``ix_project_branch_changes_listing`` serves this order.
    return (
        select(Change)
        .where(*filters)
        .order_by(col(Change.resource_kind), col(Change.display_name), col(Change.id))
    )


def list_branch_changes(
    session: Session,
    branch: ProjectBranch,
    *,
    kinds: Sequence[str] | None = None,
    states: Sequence[str] | None = None,
    staged: bool | None = None,
    search: str | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> list[ProjectBranchChange]:
    statement = branch_changes_query(
        session, branch, kinds=kinds, states=states, staged=staged, search=search
    )
    if offset:
        statement = statement.offset(offset)
    if limit is not None:
        statement = statement.limit(limit)
    return list(session.exec(statement).all())


def count_branch_changes_capped(
    session: Session,
    branch: ProjectBranch,
    *,
    cap: int,
    kinds: Sequence[str] | None = None,
    states: Sequence[str] | None = None,
    staged: bool | None = None,
    search: str | None = None,
) -> int:
    """Count up to ``cap`` + 1 matching rows and stop — bounded at any size.

    The inline-checks threshold only needs to know WHICH SIDE of the bound a
    branch is on. A full ``count(*)`` walks every matching row: seconds
    on a large branch while a materialization is writing — the exact hot path this probe sits
    on. Filters accepted for the same reason: a FILTERED count (a ``states`` filter compares the
    two fingerprint columns, which no index covers) walks every branch row too, so the tool's
    narrowed pages need the same bound.
    """
    stage = load_stage_state(session, branch.id)
    filters = _change_filters(
        branch, stage, kinds=kinds, states=states, staged=staged, search=search
    )
    return _scalar_count(
        session,
        select(func.count()).select_from(
            select(1).select_from(Change).where(*filters).limit(cap + 1).subquery()
        ),
    )


def count_branch_changes(
    session: Session,
    branch: ProjectBranch,
    *,
    kinds: Sequence[str] | None = None,
    states: Sequence[str] | None = None,
    staged: bool | None = None,
    search: str | None = None,
) -> int:
    stage = load_stage_state(session, branch.id)
    filters = _change_filters(
        branch, stage, kinds=kinds, states=states, staged=staged, search=search
    )
    return _scalar_count(session, select(func.count()).select_from(Change).where(*filters))


def summarize_branch_changes(session: Session, branch: ProjectBranch) -> dict[str, Any]:
    """Whole-branch counts, so a caller never has to page to know the shape.

    One grouped scan, not one per state: this runs on every tool call and the
    per-state counts were six full passes over the same rows.
    """

    stage = load_stage_state(session, branch.id)
    state_case = case(
        *[(state_clause(state, stage), state) for state in CHANGE_STATES],
        else_=CHANGE_STATES[-1],
    )
    by_kind: dict[str, int] = {}
    by_state: dict[str, int] = {}
    total = 0
    rows = session.exec(
        select(Change.resource_kind, state_case, func.count())
        .where(Change.branch_id == branch.id)
        .group_by(col(Change.resource_kind), state_case)
    ).all()
    for kind, state, count in rows:
        by_kind[str(kind)] = by_kind.get(str(kind), 0) + int(count)
        by_state[str(state)] = by_state.get(str(state), 0) + int(count)
        total += int(count)
    return {"total": total, "by_state": by_state, "by_kind": by_kind}


def set_change_staged(
    session: Session,
    *,
    branch: ProjectBranch,
    change_id: uuid.UUID,
    staged: bool,
    actor_id: uuid.UUID | None,
) -> ProjectBranchChange:
    if branch.status != "active":
        raise ValueError("the branch is not writable")
    change = session.get(Change, change_id)
    if change is None or change.branch_id != branch.id:
        raise ValueError("branch change not found")
    if change.after_fingerprint is None:
        raise ValueError("branch change has no current fingerprint")
    set_staged(change, lock_stage_state(session, branch), staged=staged, actor_id=actor_id)
    session.add(change)
    session.flush()
    return change


def stage_changes(
    session: Session,
    *,
    branch: ProjectBranch,
    changes: Iterable[ProjectBranchChange],
    staged: bool,
    actor_id: uuid.UUID | None,
) -> tuple[list[ProjectBranchChange], list[ProjectBranchChange]]:
    """Bulk ``git add``/``git restore --staged``: one row write per flipped change.

    Returns ``(applied, skipped)``. A change with no current fingerprint has
    nothing to stage, so it is reported rather than aborting the whole batch --
    the caller names every skipped resource so nothing is dropped silently.
    """

    if branch.status != "active":
        raise ValueError("the branch is not writable")
    applied: list[ProjectBranchChange] = []
    skipped: list[ProjectBranchChange] = []
    stage = lock_stage_state(session, branch)
    for change in changes:
        if change.branch_id != branch.id:
            raise ValueError("branch change not found")
        if change.after_fingerprint is None:
            skipped.append(change)
            continue
        if is_staged(change, stage) == staged:
            continue
        set_staged(change, stage, staged=staged, actor_id=actor_id)
        session.add(change)
        applied.append(change)
    session.flush()
    return applied, skipped


def stage_every_change(
    session: Session,
    *,
    branch: ProjectBranch,
    staged: bool,
) -> tuple[int, list[ProjectBranchChange]]:
    """Stage (or unstage) the whole ledger with one branch write instead of a row each.

    Returns ``(applied, skipped)`` like ``stage_changes``: the number of changes
    that flip, and the unstaged changes with no current version, which cannot
    be staged. Both are reads. Staging covers the changes whose current version
    is not already committed, as the background stage run does: staging an
    already committed version would commit nothing.
    """

    if branch.status != "active":
        raise ValueError("the branch is not writable")
    stage = lock_stage_state(session, branch)
    skipped: list[ProjectBranchChange] = []
    if staged:
        skipped = list(
            session.exec(
                select(Change).where(
                    Change.branch_id == branch.id,
                    ~staged_clause(stage),
                    col(Change.after_fingerprint).is_(None),
                )
            ).all()
        )
    applied = count_stage_flips(session, branch, staged=staged)
    if staged:
        stage_all(session, branch, lock=False)
    else:
        unstage_all(session, branch, lock=False)
    session.flush()
    return applied, skipped


def stage_selection(
    session: Session,
    *,
    branch: ProjectBranch,
    changes: Sequence[ProjectBranchChange] | None,
    filters: dict[str, Any],
    staged: bool,
    actor_id: uuid.UUID | None,
    limit: int | None = None,
    exclude_ids: Sequence[uuid.UUID] = (),
) -> tuple[int, list[ProjectBranchChange]]:
    """Stage named changes, or every change matching ``filters`` (``changes`` None).

    Returns ``(applied, skipped)`` like ``stage_changes``. Matching everything
    is one branch write (``stage_every_change``); a narrower selection is one
    ``UPDATE`` of the changes it flips, at most ``limit`` of them in review
    order. Like stage all, staging by filter skips versions already committed;
    named changes stage as ``set_change_staged`` does. Changes with no current
    version are named in ``skipped``. ``exclude_ids`` are never selected.
    """

    if changes is None and limit is None and not any(filters.values()) and not exclude_ids:
        return stage_every_change(session, branch=branch, staged=staged)
    if branch.status != "active":
        raise ValueError("the branch is not writable")
    stage = lock_stage_state(session, branch)
    where: list[Any]
    if changes is not None:
        if any(change.branch_id != branch.id for change in changes):
            raise ValueError("branch change not found")
        where = [col(Change.id).in_([change.id for change in changes])]
    else:
        selector = {"kinds": None, "states": None, "search": None, **filters}
        where = _change_filters(branch, stage, staged=None, **selector)
    if exclude_ids:
        # One array bind, however many changes are excluded.
        where.append(
            col(Change.id) != func.all(cast(list(exclude_ids), ARRAY(PGUUID(as_uuid=True))))
        )
    skipped = list(
        session.exec(
            select(Change)
            .where(Change.branch_id == branch.id, col(Change.after_fingerprint).is_(None), *where)
            .order_by(col(Change.resource_kind), col(Change.display_name), col(Change.id))
        ).all()
    )
    applied = set_staged_where(
        session,
        branch,
        stage,
        where,
        staged=staged,
        actor_id=actor_id,
        limit=limit,
        uncommitted_only=changes is None,
    )
    session.flush()
    return applied, skipped


__all__ = [
    "CHANGE_STATES",
    "count_branch_changes",
    "count_branch_changes_capped",
    "branch_changes_query",
    "list_branch_changes",
    "set_change_staged",
    "stage_changes",
    "stage_every_change",
    "stage_selection",
    "state_clause",
    "summarize_branch_changes",
]
