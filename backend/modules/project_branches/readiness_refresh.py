"""Merge readiness kept current per commit, so a merge re-checks only what changed since.

Every commit (``commit_delta.finish_commit``) asks for a readiness refresh
once its transaction commits. The refresh runs in a worker
(``workers/project_branch_readiness``) through ``stored_branch_checks``: for a
branch with a stored verdict it re-checks the commit's delta and whatever
Main or the worktree changed since the stored watermark, and stores the new
verdict; for a branch without one (its first commit, or a first commit made
before readiness was stored per commit) it runs the full check once, in the
background rather than at merge time. A merge then re-checks only the changes
after the last refresh.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import event, text
from sqlmodel import Session

from backend.models.project_branches import ProjectBranch
from backend.modules.project_branches.branch_checks import branch_checks_with_conflicts
from backend.modules.project_branches.branches import latest_branch_commit
from backend.modules.project_branches.readiness_store import stored_branch_checks

logger = logging.getLogger(__name__)

_PENDING_KEY = "lodge_pending_branch_readiness_refreshes"
#: A refresh re-runs while commits land during it, at most this many times.
MAX_PASSES = 3
#: Namespace of the session advisory lock one refresh per branch holds.
_LOCK_NAMESPACE = 0x62726473  # "brds"


def request_readiness_refresh(session: Session, branch_id: uuid.UUID) -> None:
    """Refresh the branch's stored readiness after this transaction commits."""

    pending: set[uuid.UUID] = session.info.setdefault(_PENDING_KEY, set())
    if not pending:
        event.listen(session, "after_commit", _send_pending, once=True)
        event.listen(session, "after_rollback", _drop_pending, once=True)
    pending.add(branch_id)


def _drop_pending(session: Session) -> None:
    session.info.pop(_PENDING_KEY, None)


def _send_pending(session: Session) -> None:
    """Send one message per committed branch. Nothing escapes: the commit already happened."""

    for branch_id in sorted(session.info.pop(_PENDING_KEY, set()), key=str):
        try:
            from backend.workers.project_branch_readiness import refresh_branch_readiness_actor

            refresh_branch_readiness_actor.send(str(branch_id))
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "could not enqueue a readiness refresh for branch %s: %s", branch_id, exc
            )


def refresh_branch_readiness(session: Session, branch_id: uuid.UUID) -> dict[str, Any] | None:
    """Store the readiness verdict of the branch's latest commit; None when there is none.

    One refresh per branch at a time: a second one returns at once, and the
    running one passes again when a commit landed while it checked. Each pass
    commits, so its verdict is stored even if a later pass fails.
    """

    key = _lock_key(branch_id)
    if not session.execute(text("SELECT pg_try_advisory_lock(:key)"), {"key": key}).scalar_one():
        session.rollback()
        return None
    try:
        report: dict[str, Any] | None = None
        checked: uuid.UUID | None = None
        for _ in range(MAX_PASSES):
            branch = session.get(ProjectBranch, branch_id)
            if branch is None or branch.status != "active":
                break
            commit = latest_branch_commit(session, branch)
            if commit is None or commit.id == checked:
                break
            report, _conflicts = stored_branch_checks(
                session,
                branch,
                full_check=branch_checks_with_conflicts,
                include_absent_deletion_conflicts=False,
            )
            checked = commit.id
            session.commit()
            session.expire_all()
        return report
    finally:
        session.rollback()
        session.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})
        session.commit()


def _lock_key(branch_id: uuid.UUID) -> int:
    return (_LOCK_NAMESPACE << 32) | (branch_id.int & 0xFFFFFFFF)


__all__ = ["MAX_PASSES", "refresh_branch_readiness", "request_readiness_refresh"]
