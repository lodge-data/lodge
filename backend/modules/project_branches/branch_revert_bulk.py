"""Atomic successor commits excluding explicitly selected committed changes.

Only the bounded selection is read. The successor supersedes the selected
entries in cancellable batches and shares the retained tree with its parent,
whose own tree is unchanged. The caller owns the run fence and commit.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from typing import Any

from sqlalchemy import update
from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.modules.project_branches.branch_commit_bulk import latest_commit
from backend.modules.project_branches.commit_delta import (
    begin_commit,
    finish_commit,
    parent_state,
    supersede,
)
from backend.modules.project_branches.commit_tree import commit_tree
from backend.modules.project_branches.stage_state import (
    is_staged,
    reset_on_write_values,
    stage_state_of,
)

MAX_REVERT_CHANGES = 20_000
_BATCH_SIZE = 1000


def revert_selected_changes(
    session: Session,
    *,
    branch: ProjectBranch,
    expected_commit_id: uuid.UUID,
    change_ids: Sequence[uuid.UUID],
    actor_id: uuid.UUID | None,
    message: str,
    checkpoint: Callable[[], None],
    progress: Callable[[str, int], None],
) -> dict[str, Any]:
    """Build a successor within a worker's fenced, branch-exclusive transaction."""

    checkpoint()
    if branch.status != "merging" or branch.archived_at is not None:
        raise ValueError("revert requires an active branch preparation run")
    if not message.strip() or len(message) > 512:
        raise ValueError("a revert message of 1 to 512 characters is required")
    ids = set(change_ids)
    if not ids or len(ids) != len(change_ids) or len(ids) > MAX_REVERT_CHANGES:
        raise ValueError(f"select 1 to {MAX_REVERT_CHANGES} distinct changes")
    parent = latest_commit(session, branch.id)
    if (
        parent is None
        or parent.id != expected_commit_id
        or parent.project_id != branch.project_id
        or parent.tenant_id != branch.tenant_id
    ):
        raise ValueError("the branch commit changed; review the latest commit before reverting")
    changes = list(
        session.exec(
            select(ProjectBranchChange).where(
                ProjectBranchChange.branch_id == branch.id,
                ProjectBranchChange.project_id == branch.project_id,
                col(ProjectBranchChange.id).in_(ids),
            )
        )
    )
    if len(changes) != len(ids) or any(c.tenant_id != branch.tenant_id for c in changes):
        raise ValueError("selected changes must belong to this project branch")
    stage = stage_state_of(branch)
    if any(
        is_staged(c, stage)
        or c.committed_fingerprint is None
        or c.after_fingerprint != c.committed_fingerprint
        for c in changes
    ):
        raise ValueError("selected changes have staged, uncommitted, or modified work")

    keys = sorted({(c.resource_kind, c.resource_id) for c in changes})
    fingerprints: dict[tuple[str, uuid.UUID], str] = {}
    for start in range(0, len(keys), _BATCH_SIZE):
        checkpoint()
        fingerprints.update(
            ((kind, resource), fingerprint)
            for kind, resource, fingerprint in commit_tree(
                session,
                parent,
                columns=("resource_kind", "resource_id", "fingerprint"),
                keys=keys[start : start + _BATCH_SIZE],
            )
        )
    if len(fingerprints) != len(changes) or any(
        fingerprints.get((c.resource_kind, c.resource_id)) != c.committed_fingerprint
        for c in changes
    ):
        raise ValueError("selected changes no longer match the committed snapshot")

    state = parent_state(session, parent, checkpoint=checkpoint, progress=progress)
    done = state.count if parent.format == 1 else 0
    successor = begin_commit(
        session, branch=branch, parent=parent, message=message.strip(), actor_id=actor_id
    )
    for start in range(0, len(keys), _BATCH_SIZE):
        checkpoint()
        batch = keys[start : start + _BATCH_SIZE]
        removed = supersede(session, commit=successor, parent=parent, keys=batch)
        if state.remove(removed) != len(batch):
            raise ValueError("retained commit changed during copy")
        done += len(batch)
        progress("copying_commit", done)
    finish_commit(session, successor, state)
    retained_count = state.count
    ordered_ids = sorted(ids)
    for start in range(0, len(ordered_ids), _BATCH_SIZE):
        checkpoint()
        batch_ids = ordered_ids[start : start + _BATCH_SIZE]
        session.exec(
            update(ProjectBranchChange)
            .where(
                col(ProjectBranchChange.branch_id) == branch.id,
                col(ProjectBranchChange.id).in_(batch_ids),
            )
            # A new version number keeps a standing stage all from covering
            # the reverted change, which is uncommitted again.
            .values(committed_fingerprint=None, **reset_on_write_values(), updated_at=utcnow())
            .execution_options(synchronize_session=False)
        )
        progress("recording_revert", done + start + len(batch_ids))
    checkpoint()
    return {
        "action": "revert",
        "commit_id": str(successor.id),
        "parent_commit_id": str(parent.id),
        "promotes": retained_count,
        "reverted": [
            {
                "change_id": str(c.id),
                "resource_kind": c.resource_kind,
                "resource_id": str(c.resource_id),
                "name": c.display_name,
                "fingerprint": fingerprints[(c.resource_kind, c.resource_id)],
            }
            for c in sorted(changes, key=lambda c: c.id)
        ],
    }
