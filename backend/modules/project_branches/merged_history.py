"""History a merge now carries to Main, for members merged before it did.

The flip promotes whole-branch history of two kinds after the per-change
promotions: settled identity-resolution review (``merge_resolution_history``)
and annotations, run history and evidence (``merge_annotations``).
``PROMOTED_HISTORY_TABLES`` names every table those steps carry. A member
merged before a table joined them still holds that table's rows under its
label; Main never saw them, and the compaction purge would delete them.

``promote_member_annotations`` runs the flip's annotation steps on such a
member, retroactively (``merge_annotations.Retroactive``), one committed window
at a time; ``backend/scripts/repairs/repair_merged_branch_history.py`` drives it after
the resolution repair. ``pending_promotions`` measures what that repair would
still carry by running it in a savepoint it rolls back, and
``require_promoted`` is the guard every purge of a member calls: a member with
history the current merge would promote is refused rather than deleted.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.models.project_branches import ProjectBranch
from backend.modules.project_branches.merge_annotation_tables import ANNOTATION_TABLES
from backend.modules.project_branches.merge_annotations import (
    Retroactive,
    annotation_kinds,
    apply_plan,
    plan_kind,
    plan_windows,
    planned_duplicates,
    promote_engagements,
)
from backend.modules.project_branches.merge_layered_progress import ignore
from backend.modules.project_branches.merge_resolution_history import (
    promote_resolution_history,
)

ENGAGEMENTS = "agent_engagements"
#: ``merge_resolution_history``'s tables, promoted together from settled decisions.
RESOLUTION_TABLES: tuple[str, ...] = (
    "entity_resolution_decisions",
    "entity_resolution_runs",
    "entity_resolution_candidates",
    "entity_merge_history",
)
#: Every table the flip promotes whole-branch, in the flip's order.
PROMOTED_HISTORY_TABLES: tuple[str, ...] = (*RESOLUTION_TABLES, *ANNOTATION_TABLES, ENGAGEMENTS)
#: ``promote_resolution_history`` count -> the table whose branch rows it promoted.
RESOLUTION_COUNTS = {
    "decisions": "entity_resolution_decisions",
    "runs": "entity_resolution_runs",
    "candidates": "entity_resolution_candidates",
    "merge_history": "entity_merge_history",
    "merge_history_without_decision": "entity_merge_history",
}
REPAIR_COMMAND = "backend/scripts/repairs/repair_merged_branch_history.py"


@dataclass(frozen=True)
class Member:
    branch: ProjectBranch
    residual_id: uuid.UUID | None
    joined_at: datetime


class UnpromotedHistory(RuntimeError):
    """A member still holds rows the current merge would carry to Main."""

    def __init__(self, branch_id: uuid.UUID, pending: dict[str, int]) -> None:
        self.branch_id = branch_id
        self.pending = pending
        listed = ", ".join(f"{table} {count}" for table, count in sorted(pending.items()))
        super().__init__(
            f"unpromoted history rows remain: {listed}; run {REPAIR_COMMAND} "
            f"--branch-id {branch_id}"
        )


def read_member(session: Session, branch_id: uuid.UUID) -> Member:
    """The branch as an active Main member; ``ValueError`` otherwise."""

    row = session.execute(
        text(
            "SELECT state, residual_branch_id, joined_at FROM project_main_members "
            "WHERE branch_id = :branch"
        ),
        {"branch": branch_id},
    ).one_or_none()
    if row is None:
        raise ValueError(f"branch {branch_id} has not been merged into Main")
    if row.state != "member":
        raise ValueError(f"branch {branch_id} is {row.state}: its history was already purged")
    branch = session.get(ProjectBranch, branch_id)
    if branch is None:
        raise ValueError(f"branch {branch_id} no longer exists")
    return Member(branch=branch, residual_id=row.residual_branch_id, joined_at=row.joined_at)


def labelled_counts(
    session: Session, branch_id: uuid.UUID, tables: Iterable[str] = PROMOTED_HISTORY_TABLES
) -> dict[str, int]:
    """Rows each table holds under the branch's label (promotable or not)."""

    counts = {
        table: int(
            session.execute(
                text(f"SELECT count(*) FROM {table} WHERE project_branch_id = :branch"),
                {"branch": branch_id},
            ).scalar_one()
        )
        for table in tables
    }
    return {table: count for table, count in counts.items() if count}


#: ``(table, kind, window, counts)`` after each committed unit of work.
AfterBatch = Callable[[str, str | None, Any, dict[str, int]], None]


def promote_member_annotations(
    session: Session,
    member: Member,
    *,
    tables: Iterable[str],
    batch_size: int,
    retroactive: Retroactive,
    after_plan: Callable[[], None] = lambda: None,
    before_batch: Callable[[], None] = lambda: None,
    after_batch: AfterBatch = lambda *_: None,
) -> dict[str, int]:
    """The flip's annotation steps for ``tables``, one window of rows per batch.

    Each table and kind is planned once over the member's rows (the plan and
    its working-copy map outlive the batches' commits; ``after_plan`` commits
    them), then applied in id windows of at most ``batch_size`` rows;
    ``before_batch`` opens each window (locks, refusals) and ``after_batch``
    ends it (commit or roll back).
    Duplicates the working-copy re-point creates keep the newest, as in the
    flip, and are counted once as ``{table}.duplicates``.
    """

    selected = set(tables)
    branch_id = member.branch.id
    totals: dict[str, int] = {}

    def add(counts: dict[str, int]) -> None:
        for name, value in counts.items():
            totals[name] = totals.get(name, 0) + value

    for table, spec in ANNOTATION_TABLES.items():
        if table not in selected:
            continue
        for kind in annotation_kinds(session, table, branch_id):
            if not plan_kind(
                session,
                table=table,
                spec=spec,
                kind=kind,
                branch_id=branch_id,
                residual_id=member.residual_id,
                on_commit_drop=False,
            ):
                continue
            add({f"{table}.duplicates": planned_duplicates(session)})
            after_plan()
            for window in plan_windows(session, batch_size):
                before_batch()
                counts = apply_plan(
                    session, table=table, spec=spec, window=window, retroactive=retroactive
                )
                after_batch(table, kind, window, counts)
                add(counts)
    if ENGAGEMENTS in selected:
        before_batch()
        counts = promote_engagements(session, branch_id, ignore)
        after_batch(ENGAGEMENTS, None, None, counts)
        add(counts)
    return totals


def promoted_rows(counts: dict[str, int]) -> dict[str, int]:
    """Branch rows promoted per table, from resolution and annotation counts."""

    rows: dict[str, int] = {}
    for name, value in counts.items():
        table = RESOLUTION_COUNTS.get(name, name)
        if table in PROMOTED_HISTORY_TABLES and value:
            rows[table] = rows.get(table, 0) + value
    return rows


def pending_promotions(session: Session, branch_id: uuid.UUID) -> dict[str, int]:
    """Rows per table the repair would still promote, measured and rolled back.

    Only tables holding a row with the member's label are measured; a member
    with none costs one indexed probe per table.
    """

    member = read_member(session, branch_id)
    labelled = labelled_counts(session, branch_id)
    if not labelled:
        return {}
    savepoint = session.begin_nested()
    try:
        counts: dict[str, int] = {}
        if any(table in labelled for table in RESOLUTION_TABLES):
            counts.update(
                promote_resolution_history(
                    session, member.branch, ignore, residual_id=member.residual_id, flip=False
                )
            )
        counts.update(
            promote_member_annotations(
                session,
                member,
                tables=labelled,
                batch_size=1 << 30,
                retroactive=Retroactive(joined_at=member.joined_at),
            )
        )
    finally:
        savepoint.rollback()
    return promoted_rows(counts)


def require_promoted(session: Session, branch_id: uuid.UUID) -> None:
    """Refuse to purge a member whose history the current merge would promote."""

    pending = pending_promotions(session, branch_id)
    if pending:
        raise UnpromotedHistory(branch_id, pending)


__all__ = [
    "ENGAGEMENTS",
    "Member",
    "PROMOTED_HISTORY_TABLES",
    "RESOLUTION_TABLES",
    "UnpromotedHistory",
    "labelled_counts",
    "pending_promotions",
    "promote_member_annotations",
    "promoted_rows",
    "read_member",
    "require_promoted",
]
