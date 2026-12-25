"""The one reader and writer of a branch change's effective staged state.

Staging used to flip ``staged`` on every change row. The column sits in
several indexes, so each flip was a non-HOT update of a hot table: staging
tens of thousands of changes took many minutes. Stage all and unstage all
now write the branch row, and a change is staged when

- it is explicitly staged (``staged``, written by a selective stage), or
- the branch's stage-all watermark covers it: it has not been written since
  (``change_seq`` at or below ``ProjectBranch.stage_watermark``), it was not
  explicitly unstaged in the current ``stage_epoch``, and stage all would have
  staged it (a current version that is not already committed).

Every write to a change draws a new ``change_seq`` and clears its explicit
state (``reset_on_write``), so a later write still unstages it. Stage all
draws a new watermark and epoch (O(1)); unstage all and commit start a new
epoch without one and clear the explicitly staged rows, which only selective
stages wrote (O(selection)). Whatever changes a covered row's qualification
(``after_fingerprint``, ``committed_fingerprint``, ``change_type``) is a write
that draws a new sequence, except a commit, which ends the watermark.

A contract test (``test_branch_stage_state_contract``) rejects reads of the
staging columns anywhere else.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import and_, case, false, func, or_, tuple_, union_all, update
from sqlalchemy.sql.elements import ColumnElement
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.project_branches import (
    PROJECT_BRANCH_CHANGE_SEQ,
    ProjectBranch,
    ProjectBranchChange,
)

Change = ProjectBranchChange


@dataclass(frozen=True)
class StageState:
    """A branch's stage-all state, read once per statement that needs it."""

    epoch: int = 0
    watermark: int | None = None
    staged_at: datetime | None = None


def stage_state_of(branch: ProjectBranch) -> StageState:
    return StageState(int(branch.stage_epoch or 0), branch.stage_watermark, branch.stage_all_at)


def load_stage_state(session: Session, branch_id: uuid.UUID) -> StageState:
    row = session.exec(
        select(
            ProjectBranch.stage_epoch, ProjectBranch.stage_watermark, ProjectBranch.stage_all_at
        ).where(ProjectBranch.id == branch_id)
    ).first()
    return StageState() if row is None else StageState(int(row[0] or 0), row[1], row[2])


def lock_stage_state(session: Session, branch: ProjectBranch) -> StageState:
    """The branch's stage state, locked until commit against other stage writers."""

    session.exec(select(ProjectBranch.id).where(ProjectBranch.id == branch.id).with_for_update())
    session.refresh(branch, ["stage_epoch", "stage_watermark", "stage_all_at"])
    return stage_state_of(branch)


# ---------------------------------------------------------------- SQL readers


def _qualifies(model: Any) -> ColumnElement[bool]:
    """What stage all stages: a current version that is not already committed."""

    return and_(
        col(model.after_fingerprint).is_not(None),
        col(model.after_fingerprint).is_distinct_from(col(model.committed_fingerprint)),
    )


def covered_clause(state: StageState, model: Any = Change) -> ColumnElement[bool]:
    """Staged by the watermark alone (never an explicitly staged row's reason)."""

    if state.watermark is None:
        return false()
    return and_(
        func.coalesce(col(model.change_seq), 0) <= state.watermark,
        col(model.stage_epoch).is_distinct_from(state.epoch),
        _qualifies(model),
    )


def staged_clause(state: StageState, model: Any = Change) -> ColumnElement[bool]:
    """Effective staged as a never-NULL predicate on ``model`` (a change alias)."""

    explicit = col(model.staged).is_(True)
    if state.watermark is None:
        return explicit
    return or_(explicit, covered_clause(state, model))


def staged_fingerprint_clause(model: Any = Change) -> ColumnElement[Any]:
    """The version a staged row commits: the explicit stage's, else the current one."""

    return case(
        (col(model.staged).is_(True), col(model.staged_fingerprint)),
        else_=col(model.after_fingerprint),
    )


def changed_after_staging_clause(model: Any = Change) -> ColumnElement[bool]:
    return and_(
        col(model.staged).is_(True),
        col(model.staged_fingerprint).is_distinct_from(col(model.after_fingerprint)),
    )


def staged_sql(alias: str, state: StageState) -> str:
    """``staged_clause`` for hand-written SQL over ``project_branch_changes``."""

    explicit = f"{alias}.staged"
    if state.watermark is None:
        return f"({explicit})"
    return (
        f"({explicit} OR (COALESCE({alias}.change_seq, 0) <= {int(state.watermark)} "
        f"AND {alias}.stage_epoch IS DISTINCT FROM {int(state.epoch)} "
        f"AND {alias}.after_fingerprint IS NOT NULL "
        f"AND {alias}.after_fingerprint IS DISTINCT FROM {alias}.committed_fingerprint))"
    )


def staged_keys(
    session: Session,
    branch: ProjectBranch,
    stage: StageState,
    *,
    after_key: tuple[str, uuid.UUID] | None = None,
    limit: int,
) -> list[tuple[str, uuid.UUID]]:
    """The next staged resource keys, in key order, through indexes only.

    Explicitly staged rows come from ``ix_project_branch_changes_staged_resource``;
    rows a stage-all watermark covers from ``ix_project_branch_changes_unsettled``,
    which holds every uncommitted version: never the committed rest of the ledger.
    """

    model = Change
    key = tuple_(col(model.resource_kind), col(model.resource_id))
    order = (col(model.resource_kind), col(model.resource_id))

    def arm(*where: Any) -> Any:
        query = select(model.resource_kind, model.resource_id).where(
            model.branch_id == branch.id, *where
        )
        if after_key is not None:
            query = query.where(key > after_key)
        return query.order_by(*order).limit(limit)

    explicit = arm(col(model.staged).is_(True))
    if stage.watermark is None:
        return [(kind, row_id) for kind, row_id in session.exec(explicit)]
    covered = arm(
        col(model.staged).is_(False),
        or_(
            col(model.committed_fingerprint).is_(None),
            col(model.after_fingerprint).is_distinct_from(col(model.committed_fingerprint)),
        ),
        covered_clause(stage),
    )
    both = union_all(explicit, covered).subquery("staged_keys")
    rows = session.execute(
        select(both.c.resource_kind, both.c.resource_id)
        .order_by(both.c.resource_kind, both.c.resource_id)
        .limit(limit)
    )
    return [(kind, row_id) for kind, row_id in rows]


# ------------------------------------------------------------- Python readers


def is_staged(change: Change, state: StageState) -> bool:
    if change.staged:
        return True
    return (
        state.watermark is not None
        and (change.change_seq or 0) <= state.watermark
        and change.stage_epoch != state.epoch
        and change.after_fingerprint is not None
        and change.after_fingerprint != change.committed_fingerprint
    )


def staged_fingerprint(change: Change, state: StageState) -> str | None:
    if change.staged:
        return change.staged_fingerprint
    return change.after_fingerprint if is_staged(change, state) else None


def staged_at(change: Change, state: StageState) -> datetime | None:
    if change.staged:
        return change.staged_at
    return state.staged_at if is_staged(change, state) else None


def change_state(change: Change, staged: bool) -> str:
    """The review state of a change, given its effective staged flag."""

    if staged:
        return "staged"
    if (
        change.committed_fingerprint is not None
        and change.after_fingerprint == change.committed_fingerprint
    ):
        return "committed"
    if change.change_type == "deleted":
        return "deleted"
    if change.committed_fingerprint is not None:
        return "modified"
    return "untracked"


def count_stage_flips(session: Session, branch: ProjectBranch, *, staged: bool) -> int:
    """How many changes stage all (or unstage all) flips: a read, never a write."""

    state = stage_state_of(branch)
    flips = and_(~staged_clause(state), _qualifies(Change)) if staged else staged_clause(state)
    return int(
        session.exec(
            select(func.count()).select_from(Change).where(Change.branch_id == branch.id, flips)
        ).one()
    )


def uncommitted_changes(
    session: Session, branch_id: uuid.UUID, *, example_limit: int = 5
) -> tuple[int, list[str]]:
    """Changes whose current version no commit holds, staged or not, and examples.

    This is the branch's ``git status``: a merge carries only commits, so any
    of these would be left behind by one.
    """

    pending = and_(col(Change.branch_id) == branch_id, _qualifies(Change))
    count = int(session.exec(select(func.count()).select_from(Change).where(pending)).one())
    examples = (
        list(
            session.exec(
                select(Change.display_name)
                .where(pending)
                .order_by(col(Change.resource_kind), col(Change.display_name))
                .limit(example_limit)
            ).all()
        )
        if count and example_limit
        else []
    )
    return count, examples


def uncommitted_detail(count: int) -> str:
    """Why a merge refuses ``count`` uncommitted changes, and what to do."""

    return (
        f"{count:,} change(s) are not committed; a merge would leave them out. "
        "Commit them, or discard the ones you do not want, before merging"
    )


def staging_view(change: Change, state: StageState) -> dict[str, Any]:
    """A change's staging as a reader shows it: state, flag, version and time."""

    staged = is_staged(change, state)
    at = staged_at(change, state)
    return {
        "state": change_state(change, staged),
        "staged": staged,
        "staged_fingerprint": staged_fingerprint(change, state),
        "staged_at": at.isoformat() if at else None,
    }


# -------------------------------------------------------------------- writers


def reset_on_write_values() -> dict[str, Any]:
    """Column values every write to a change sets: unstaged, with a new sequence."""

    return {
        "staged": False,
        "staged_fingerprint": None,
        "staged_at": None,
        "staged_by": None,
        "stage_epoch": None,
        "change_seq": PROJECT_BRANCH_CHANGE_SEQ.next_value(),
    }


def reset_on_write(change: Change) -> None:
    for name, value in reset_on_write_values().items():
        setattr(change, name, value)


def set_staged(
    change: Change, state: StageState, *, staged: bool, actor_id: uuid.UUID | None
) -> None:
    """Selective ``git add`` / ``git restore --staged`` of one change."""

    change.staged = staged
    change.staged_fingerprint = change.after_fingerprint if staged else None
    change.staged_at = datetime.now(timezone.utc) if staged else None
    change.staged_by = actor_id if staged else None
    # An explicit unstage must also keep the watermark from covering the row.
    change.stage_epoch = None if staged else state.epoch


def set_staged_where(
    session: Session,
    branch: ProjectBranch,
    state: StageState,
    where: list[Any],
    *,
    staged: bool,
    actor_id: uuid.UUID | None,
    limit: int | None = None,
    uncommitted_only: bool = False,
) -> int:
    """``set_staged`` on every change matching ``where``, as one statement.

    Writes only the changes that flip and returns how many did; a change with
    no current version is never staged. ``uncommitted_only`` stages only what
    stage all would (a version not already committed), so a selection by
    filter never re-stages committed work. ``limit`` flips at most that many,
    in review order (``ix_project_branch_changes_listing``).
    """

    flips: ColumnElement[bool] = and_(
        col(Change.branch_id) == branch.id,
        col(Change.after_fingerprint).is_not(None),
        ~staged_clause(state) if staged else staged_clause(state),
        *where,
        *([_qualifies(Change)] if staged and uncommitted_only else []),
    )
    if limit is not None:
        flips = col(Change.id).in_(
            select(Change.id)
            .where(flips)
            .order_by(col(Change.resource_kind), col(Change.display_name), col(Change.id))
            .limit(limit)
        )
    values: dict[str, Any] = {
        "staged": staged,
        "staged_fingerprint": col(Change.after_fingerprint) if staged else None,
        "staged_at": datetime.now(timezone.utc) if staged else None,
        "staged_by": actor_id if staged else None,
        "stage_epoch": None if staged else state.epoch,
    }
    with project_branch_scope(branch.id):
        result = session.execute(
            update(Change)
            .where(col(Change.branch_id) == branch.id, flips)
            .values(**values)
            .execution_options(synchronize_session="fetch")
        )
    return int(getattr(result, "rowcount", 0) or 0)


def committed_values() -> dict[str, Any]:
    """What recording a commit writes to each staged row it committed."""

    return {
        "committed_fingerprint": staged_fingerprint_clause(),
        **{name: value for name, value in reset_on_write_values().items() if name != "change_seq"},
    }


def _save(session: Session, branch: ProjectBranch, state: StageState) -> None:
    branch.stage_epoch = state.epoch
    branch.stage_watermark = state.watermark
    branch.stage_all_at = state.staged_at
    session.add(branch)
    session.flush()


def _current(session: Session, branch: ProjectBranch, lock: bool) -> StageState:
    # A branch job owns its branch (status ``merging`` fences writers) and must
    # not lock the branch row before its run fence, so it passes lock=False.
    return lock_stage_state(session, branch) if lock else stage_state_of(branch)


def stage_all(session: Session, branch: ProjectBranch, *, lock: bool = True) -> None:
    """Stage every change with an uncommitted current version, in O(1).

    Explicitly staged rows stay staged; explicit unstages of the old epoch no
    longer apply, as they did not when every row was flipped.
    """

    state = _current(session, branch, lock)
    watermark = int(session.execute(select(PROJECT_BRANCH_CHANGE_SEQ.next_value())).scalar_one())
    _save(
        session,
        branch,
        StageState(state.epoch + 1, watermark, datetime.now(timezone.utc)),
    )


def end_staging(session: Session, branch: ProjectBranch) -> None:
    """End a stage all once a commit recorded (and cleared) every staged row."""

    _save(session, branch, StageState(stage_state_of(branch).epoch + 1))


def unstage_all(session: Session, branch: ProjectBranch, *, lock: bool = True) -> None:
    """Unstage every change: one branch write plus the explicitly staged rows."""

    state = _current(session, branch, lock)
    with project_branch_scope(branch.id):
        session.execute(
            update(Change)
            .where(col(Change.branch_id) == branch.id, col(Change.staged).is_(True))
            .values(**{k: v for k, v in reset_on_write_values().items() if k != "change_seq"})
            .execution_options(synchronize_session="fetch")
        )
    _save(session, branch, StageState(state.epoch + 1))


__all__ = [
    "StageState",
    "change_state",
    "changed_after_staging_clause",
    "committed_values",
    "count_stage_flips",
    "end_staging",
    "covered_clause",
    "is_staged",
    "load_stage_state",
    "lock_stage_state",
    "reset_on_write",
    "reset_on_write_values",
    "set_staged",
    "set_staged_where",
    "stage_all",
    "stage_state_of",
    "staged_at",
    "staged_clause",
    "staged_fingerprint",
    "staged_fingerprint_clause",
    "uncommitted_changes",
    "uncommitted_detail",
    "staged_keys",
    "staged_sql",
    "staging_view",
    "unstage_all",
]
