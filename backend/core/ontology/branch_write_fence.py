"""Only an active branch takes data writes: the fence a branch run relies on.

A branch run (stage, commit, revert, rebase, merge, delete) sets the branch's
status before it reads the branch, so a write that lands later would be missed
by the run, or, for a merge, become Main without ever being committed.

Every write transaction to a branch takes the branch's write lock shared, once,
and reads its status; a run takes the same lock exclusively before it changes
the status (``exclude_branch_writers``), so it waits for every write already in
flight, and every later write sees the new status and is refused. The lock is a
transaction-scoped advisory lock: concurrent writers do not conflict with each
other and nothing is written to the branch row. Branch runs write under
``allow_project_branch_promotion`` and are not fenced by their own status. Run
recovery and the pipeline worker settle runs a closed branch left behind
(``settles_branch_runs``); any work recovery redelivers is fenced like any other.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import text
from sqlalchemy.orm import Session as OrmSession

_FENCE_KEY = "project_branch_write_fence"
_SETTLES_RUNS_KEY = "project_branch_settles_runs"
_LOCK_KEY = "hashtextextended('lodge.project_branch_write:' || CAST(:branch AS text), 0)"


@contextmanager
def settles_branch_runs(session: OrmSession) -> Iterator[None]:
    """Let run records be settled after their branch stopped taking writes."""

    previous = session.info.get(_SETTLES_RUNS_KEY, False)
    session.info[_SETTLES_RUNS_KEY] = True
    try:
        yield
    finally:
        session.info[_SETTLES_RUNS_KEY] = previous


def require_writable_branch(
    session: OrmSession, scope: uuid.UUID, violation: type[Exception]
) -> None:
    """Refuse a write to ``scope`` unless the branch is active; fence runs until commit."""

    transaction = session.get_transaction()
    if session.info.get(_FENCE_KEY) == (transaction, scope):
        return
    params = {"branch": scope}
    # Two statements: the status must be read with a snapshot taken after the
    # lock is granted, so a run that changed it while we waited is seen.
    session.execute(text(f"SELECT pg_advisory_xact_lock_shared({_LOCK_KEY})"), params)
    status = session.execute(
        text("SELECT status FROM project_branches WHERE id = :branch"), params
    ).scalar_one_or_none()
    if status is None:
        raise violation("the checked-out project branch no longer exists")
    if session.info.get(_SETTLES_RUNS_KEY):
        return
    if status == "merged":
        raise violation(
            "this branch was merged into Main and is read-only. Switch to Main, then try again"
        )
    if status in ("archived", "deleted"):
        # No run ever leaves these: waiting does not help, switching does.
        raise violation(
            f"this branch is {status} and takes no changes. "
            "Switch to Main or an active branch, then try again"
        )
    if status != "active":
        raise violation(
            f"this branch is {status}: it takes no writes until that finishes. "
            "Wait for the branch run to end, then retry"
        )
    session.info[_FENCE_KEY] = (transaction, scope)


def exclude_branch_writers(session: OrmSession, branch_id: uuid.UUID) -> None:
    """Wait for writes in flight to ``branch_id``; hold new ones off until commit."""

    session.execute(text(f"SELECT pg_advisory_xact_lock({_LOCK_KEY})"), {"branch": branch_id})


__all__ = ["exclude_branch_writers", "require_writable_branch", "settles_branch_runs"]
