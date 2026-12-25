"""Refuse a branch-illegal operation before it does the work, not after.

The branch write guard runs in ``before_flush``, which is the last possible
moment. That is correct as *enforcement* -- nothing reaches the database
without passing it -- but it makes every violation maximally expensive,
because a flush happens at the end:

* a merge promoted every resource, then died stamping its own branch row
* a connector sync fetched every file, then died
  writing ``pipeline_runs``
* a materialization processed every identity, then died superseding
  Main's resolution contracts
* the next one processed every row before failing

Each of those is an hour of work discarded to a condition that was knowable
at second zero: the table it needed to write is Main-only, and a branch was
checked out. Nothing about that depends on the data.

Preflight moves the same question to the start. An operation declares the
tables it will write, and a branch-illegal write fails immediately with the
table named and the remedy stated. The flush guard stays exactly as it is --
this does not replace enforcement, it front-runs it, so the common failure
costs a second instead of an hour.
"""

from __future__ import annotations

from collections.abc import Iterable

from backend.core.ontology.branch_scope import (
    BranchScopeViolation,
    current_project_branch_id,
)


def branch_illegal_writes(tables: Iterable[str]) -> list[str]:
    """Which of ``tables`` cannot be written from the current scope.

    Empty on Main, where every table is writable. Empty inside a branch for
    any branch-scoped table. Non-empty only for the Main-only control-plane
    tables, which is the case worth failing fast on.
    """

    from backend.core.project_branches.contract import (
        MAIN_ONLY_PROJECT_TABLES,
        SELF_WRITABLE_MAIN_ONLY_TABLES,
    )

    if current_project_branch_id() is None:
        return []
    return sorted(
        {
            table
            for table in tables
            if table in MAIN_ONLY_PROJECT_TABLES
            # A branch drives its own lifecycle row; that is a reviewed
            # exemption in the manifest, not a violation.
            and table not in SELF_WRITABLE_MAIN_ONLY_TABLES
        }
    )


def preflight_branch_writes(
    *,
    operation: str,
    writes: Iterable[str],
    remedy: str | None = None,
) -> None:
    """Fail now if ``operation`` cannot legally write what it is about to.

    ``writes`` is the set of tables the operation will touch -- declared by
    the operation itself, because only it knows. Over-declaring is safe and
    cheap; under-declaring just leaves the flush guard as the backstop it
    already was.
    """

    blocked = branch_illegal_writes(writes)
    if not blocked:
        return
    detail = remedy or ("Run this on Main, or use the branch-scoped equivalent if one exists.")
    raise BranchScopeViolation(
        f"{operation} cannot run inside a project branch: it writes "
        f"{', '.join(blocked)}, which {'is' if len(blocked) == 1 else 'are'} "
        f"Main-only. {detail} "
        "(Checked before the work started so nothing is discarded.)"
    )


def branch_writes_permitted(tables: Iterable[str]) -> bool:
    """Non-raising form, for callers that degrade instead of failing.

    A connector sync, for example, keeps running inside a branch and simply
    skips its legacy Main-only bookkeeping rather than refusing the sync.
    """

    return not branch_illegal_writes(tables)


__all__ = [
    "branch_illegal_writes",
    "branch_writes_permitted",
    "preflight_branch_writes",
]
