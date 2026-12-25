"""Which branch scopes a recovery sweep has to visit.

``active_project_branch_scopes`` yields Main plus branches in status
``active``. That is one status too few: a branch entering ``merging`` would switch
recovery OFF for every run inside it. A merge run that dies is a merge run nobody
sweeps, and the branch stays wedged in ``merging`` for good.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

from sqlmodel import Session, col, select

#: Branch statuses whose runtime rows are still worth recovering. ``merging``
#: and ``deleting`` are in flight BY a run, so excluding them excludes exactly
#: the runs that need the sweep most.
RECOVERABLE_BRANCH_STATUSES: tuple[str, ...] = ("active", "merging", "deleting")


def recoverable_project_branch_scopes(session: Session) -> Iterator[uuid.UUID | None]:
    """Yield Main, then every branch a run can still be recovered inside.

    Reads only the branch control plane. Callers must enter each returned
    scope before touching branch-owned runtime rows.
    """

    # Imported here, not at module scope: an adopting run table mixes in
    # RunLeaseMixin from this package, so a package-level model import makes
    # every such model a circular import of the lifecycle that describes it.
    from backend.models.project_branches import ProjectBranch

    yield None
    branch_ids = session.exec(
        select(ProjectBranch.id)
        .where(col(ProjectBranch.status).in_(RECOVERABLE_BRANCH_STATUSES))
        # An archived branch is still sweepable while a delete run is
        # unwinding it: the delete stamps archived_at partway through, and a
        # run that dies after that stamp would otherwise become unreachable.
        .where(
            col(ProjectBranch.archived_at).is_(None)
            | col(ProjectBranch.status).in_(("merging", "deleting"))
        )
        .order_by(col(ProjectBranch.id))
    ).all()
    yield from branch_ids


__all__ = ["RECOVERABLE_BRANCH_STATUSES", "recoverable_project_branch_scopes"]
