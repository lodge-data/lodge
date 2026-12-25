"""Compact one member end to end: every Main table, then the purge and the flip.

The flip to ``compacted`` is the last step and runs only once no Main table
holds a row with the member's label, checked under a lock on the member row.
Until then the member stays ``member`` and every labelled row stays Main, so a
cancelled or failed run leaves Main exactly as it was.
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.project_branches.compaction import (
    CompactionHooks,
    CompactionLockTimeout,
    CompactionProgress,
    CompactionSettings,
    compact_table,
    ensure_cursors,
    member_main_tables,
    plan_progress,
    read_member,
)
from backend.modules.project_branches.compaction_batches import (
    begin_batch,
    has_labelled_rows,
    relabel_by_label,
)

logger = logging.getLogger(__name__)

COMPACTED = "compacted"
INCOMPLETE = "incomplete"
PURGE_STAGE = "purging_branch_history"


def compact_member(
    session: Session,
    branch_id: uuid.UUID,
    settings: CompactionSettings,
    hooks: CompactionHooks,
) -> tuple[str, CompactionProgress]:
    """Relabel every Main table of the member, then purge and flip it.

    Returns ``compacted``, or ``incomplete`` when a table stayed locked through
    its retries; the cursors keep the position for the next run.
    """

    member = read_member(session, branch_id)
    if member is None or member.state != "member":
        raise ValueError(f"branch {branch_id} is not an active Main member")
    tables = member_main_tables()
    cursors = ensure_cursors(session, branch_id, tables)
    progress = plan_progress(session, branch_id, cursors)
    session.commit()
    hooks.publish("planned", progress)
    for table in tables:
        # A finished table is checked again: a late row may carry the label.
        if cursors[table].finished_at is not None and not has_labelled_rows(
            session, table, branch_id
        ):
            continue
        try:
            finished = compact_table(
                session, branch_id, table, cursors[table], progress, settings, hooks
            )
        except CompactionLockTimeout:
            finished = False
        if finished:
            progress.finish(table)
        if not finished:
            logger.info("main compaction of %s: %s stayed locked; resuming later", branch_id, table)
            return INCOMPLETE, progress
    finish_member(session, branch_id, settings, hooks, progress)
    return COMPACTED, progress


def finish_member(
    session: Session,
    branch_id: uuid.UUID,
    settings: CompactionSettings,
    hooks: CompactionHooks,
    progress: CompactionProgress,
) -> None:
    """Purge the member's branch history, then mark it compacted."""

    from backend.modules.project_branches.merge_leftovers import (
        member_leftover_tables,
        park_member_leftovers,
    )
    from backend.modules.project_branches.merged_history import require_promoted
    from backend.modules.project_branches.purge import purge_branch_state

    hooks.checkpoint()
    hooks.publish(PURGE_STAGE, progress)
    # The purge deletes every row still labelled with the member. A per-change
    # resource the merge did not take is one of them: park it on the merge's
    # residual branch, where it stays recoverable, before anything is deleted.
    residual_id = session.execute(
        text("SELECT residual_branch_id FROM project_main_members WHERE branch_id = :branch"),
        {"branch": branch_id},
    ).scalar_one_or_none()
    if residual_id is not None:
        # History the merge carries to Main must reach it first: parking moves
        # every member row still labelled, and the purge below checks it too.
        require_promoted(session, branch_id)
        parked = park_member_leftovers(session, branch_id, residual_id)
        hooks.commit_fence(session)
        session.commit()
        if parked:
            logger.info(
                "main compaction of %s kept unmerged rows on its residual: %s", branch_id, parked
            )
    elif unpromoted := member_leftover_tables(session, branch_id):
        raise ValueError(
            f"member {branch_id} holds unmerged rows in {', '.join(unpromoted)} and has no "
            "residual branch to keep them; refusing to purge them"
        )

    def publish_purge(stage: str, _completed: int, _total: int, _records: int) -> None:
        hooks.publish(PURGE_STAGE, progress)

    report = purge_branch_state(
        session,
        branch_id=branch_id,
        publish_progress=publish_purge,
        checkpoint=hooks.checkpoint,
        commit_between_batches=True,
        commit_fence=hooks.commit_fence,
        preserve_history=True,
        compacted_member=True,
    )
    hooks.commit_fence(session)
    session.commit()
    logger.info("main compaction of %s purged branch history: %s", branch_id, report)
    _flip(session, branch_id, hooks)
    hooks.publish(COMPACTED, progress)
    _sweep_stragglers(session, branch_id, settings, hooks)


def _flip(session: Session, branch_id: uuid.UUID, hooks: CompactionHooks) -> None:
    member = read_member(session, branch_id, lock=True)
    if member is None or member.state != "member":
        session.rollback()
        return
    remaining = [
        table for table in member_main_tables() if has_labelled_rows(session, table, branch_id)
    ]
    if remaining:
        session.rollback()
        raise RuntimeError(f"rows reappeared with the member label in {', '.join(remaining)}")
    session.execute(
        text(
            "UPDATE project_main_members SET state = 'compacted', compacted_at = now(), "
            "updated_at = now() WHERE branch_id = :branch"
        ),
        {"branch": branch_id},
    )
    hooks.commit_fence(session)
    session.commit()


def _sweep_stragglers(
    session: Session,
    branch_id: uuid.UUID,
    settings: CompactionSettings,
    hooks: CompactionHooks,
) -> dict[str, int]:
    """Relabel rows a racing Main insert gave the member label during the flip.

    An adoption trigger that found a member row just before compaction
    relabelled it gives a Main insert the member's label. Such a row is Main
    content and must end up unlabelled.
    """

    swept: dict[str, int] = {}
    for table in member_main_tables():
        begin_batch(
            session,
            lock_timeout=settings.lock_timeout,
            statement_timeout=settings.statement_timeout,
        )
        rows = relabel_by_label(
            session, table, branch_id, limit=hooks.pacer.policy.max_batch_rows
        ).rows
        hooks.commit_fence(session)
        session.commit()
        if rows:
            swept[table] = rows
    if swept:
        logger.warning("main compaction of %s relabelled late rows: %s", branch_id, swept)
    return swept


__all__ = ["COMPACTED", "INCOMPLETE", "compact_member", "finish_member"]
