"""Branch commits whose cost is proportional to the staged changes.

A commit writes one entry per staged change and supersedes the parent tree's
entry for the same resource (``commit_delta``); the unchanged rest of the tree
is shared with the parent through ``commit_tree``. Staged rows are read in
resource-key batches through indexes (``staged_keys``), and the commit ends
staging with one branch write (``stage_state``).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import datetime, timezone

from sqlalchemy import tuple_, update
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchChange,
    ProjectBranchCommit,
)
from backend.modules.project_branches.commit_delta import (
    begin_commit,
    finish_commit,
    insert_entries,
    parent_state,
    supersede,
)
from backend.modules.project_branches.commit_tree import tree_exceeds
from backend.modules.project_branches.stage_state import (
    changed_after_staging_clause,
    committed_values,
    end_staging,
    stage_state_of,
    staged_fingerprint_clause,
    staged_keys,
)

_BATCH_SIZE = 1000
#: The most staged changes a commit takes inside an HTTP request. A commit is
#: O(staged changes) (``commit_delta``); about 0.6 s for 10,000 on a local
#: Postgres. A larger commit is never refused or split: the API hands it to the
#: background ``commit`` branch run, which commits everything staged.
INLINE_COMMIT_LIMIT = 10_000


def latest_commit(session: Session, branch_id: uuid.UUID) -> ProjectBranchCommit | None:
    """The head of the branch's commit chain."""

    return session.exec(
        select(ProjectBranchCommit)
        .where(ProjectBranchCommit.branch_id == branch_id)
        .order_by(col(ProjectBranchCommit.seq).desc())
        .limit(1)
    ).first()


def exceeds_inline_commit(session: Session, branch: ProjectBranch, limit: int) -> bool:
    """Whether committing ``branch`` now is too large for one HTTP request."""

    stage = stage_state_of(branch)
    if len(staged_keys(session, branch, stage, limit=limit + 1)) > limit:
        return True
    parent = latest_commit(session, branch.id)
    # Only a snapshot parent is read in full, to derive the first delta hash.
    return parent is not None and parent.format == 1 and tree_exceeds(session, parent, limit)


def commit_staged_changes(
    session: Session,
    *,
    branch: ProjectBranch,
    actor_id: uuid.UUID | None,
    message: str,
    checkpoint: Callable[[], None] | None = None,
    progress: Callable[[str, int], None] | None = None,
    preparing: bool = False,
) -> ProjectBranchCommit:
    """Commit the staged changes as a delta over the branch head."""

    if not preparing:
        session.exec(
            select(ProjectBranch).where(ProjectBranch.id == branch.id).with_for_update()
        ).one()
        session.refresh(branch)
    if branch.status != ("merging" if preparing else "active"):
        raise ValueError("only an active branch can be committed")
    message = message.strip()
    if not message:
        raise ValueError("commit message is required")
    session.refresh(branch, ["stage_epoch", "stage_watermark", "stage_all_at"])
    stage = stage_state_of(branch)
    parent = latest_commit(session, branch.id)
    if not staged_keys(session, branch, stage, limit=1):
        raise ValueError("stage at least one change before committing")
    changed_after_staging = session.exec(
        select(ProjectBranchChange.id)
        .where(ProjectBranchChange.branch_id == branch.id, changed_after_staging_clause())
        .limit(1)
    ).first()
    if changed_after_staging is not None:
        raise ValueError("a staged change changed after staging; stage it again")

    state = parent_state(session, parent, checkpoint=checkpoint, progress=progress)
    commit = begin_commit(session, branch=branch, parent=parent, message=message, actor_id=actor_id)
    key = tuple_(col(ProjectBranchChange.resource_kind), col(ProjectBranchChange.resource_id))
    after_key: tuple[str, uuid.UUID] | None = None
    # Progress stays cumulative after a snapshot parent was hashed.
    processed = state.count if parent is not None and parent.format == 1 else 0
    while True:
        if checkpoint:
            checkpoint()
        keys = staged_keys(session, branch, stage, after_key=after_key, limit=_BATCH_SIZE)
        if not keys:
            break
        state.remove(supersede(session, commit=commit, parent=parent, keys=keys))
        source = select(  # type: ignore[call-overload]
            col(ProjectBranchChange.resource_kind).label("resource_kind"),
            col(ProjectBranchChange.resource_id).label("resource_id"),
            col(ProjectBranchChange.logical_resource_id).label("logical_resource_id"),
            col(ProjectBranchChange.display_name).label("display_name"),
            col(ProjectBranchChange.change_type).label("change_type"),
            staged_fingerprint_clause().label("fingerprint"),
            col(ProjectBranchChange.details).label("details"),
        ).where(ProjectBranchChange.branch_id == branch.id, key.in_(keys))
        written = state.add(
            insert_entries(
                session, branch=branch, commit=commit, source=source.subquery("staged_batch")
            )
        )
        if written != len(keys):
            raise ValueError("commit tree changed during copy")
        processed += written
        after_key = keys[-1]
        if progress:
            progress("copying_commit", processed)
    finish_commit(session, commit, state)
    if checkpoint:
        checkpoint()
    now = datetime.now(timezone.utc)
    # Keep the commit and ledger transition atomic, but bound each statement
    # so a large ledger does not exhaust the worker's statement timeout. A
    # recorded row is no longer staged, so each seek starts past the last.
    after_key = None
    with project_branch_scope(branch.id):
        while True:
            if checkpoint:
                checkpoint()
            keys = staged_keys(session, branch, stage, after_key=after_key, limit=_BATCH_SIZE)
            if not keys:
                break
            session.exec(
                update(ProjectBranchChange)
                .where(col(ProjectBranchChange.branch_id) == branch.id, key.in_(keys))
                .values(**committed_values(), updated_at=now)
                .execution_options(synchronize_session=False)
            )
            after_key = keys[-1]
            processed += len(keys)
            if progress:
                progress("recording_commit", processed)
    # Every staged change is committed: staging ends with one branch write.
    end_staging(session, branch)
    session.flush()
    return commit


__all__ = [
    "INLINE_COMMIT_LIMIT",
    "commit_staged_changes",
    "exceeds_inline_commit",
    "latest_commit",
]
