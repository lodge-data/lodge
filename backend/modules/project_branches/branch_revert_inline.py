"""Inline reverts that read and write only the reverted resources."""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from typing import Any

from sqlalchemy import tuple_
from sqlmodel import Session, col, select

from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchChange,
    ProjectBranchCommit,
)
from backend.modules.project_branches.commit_delta import (
    begin_commit,
    finish_commit,
    parent_state,
    supersede,
)
from backend.modules.project_branches.commit_tree import (
    Key,
    commit_tree,
    tree_exceeds,
    written_entries,
)
from backend.modules.project_branches.stage_state import reset_on_write

_INLINE_LIMIT = 1000


def _introduced(session: Session, commit: ProjectBranchCommit) -> dict[Key, str]:
    """Resources whose fingerprint ``commit`` changed relative to its parent."""

    if commit.format == 1 and tree_exceeds(session, commit, _INLINE_LIMIT):
        raise ValueError(
            "Use the background revert action with selected change IDs for this large commit"
        )
    written = {
        (kind, resource): fingerprint
        for kind, resource, fingerprint in written_entries(session, commit)
    }
    parent = (
        session.get(ProjectBranchCommit, commit.parent_commit_id)
        if commit.parent_commit_id
        else None
    )
    previous = {} if parent is None else _fingerprints(session, parent, written)
    return {key: fp for key, fp in written.items() if previous.get(key) != fp}


def _fingerprints(
    session: Session, commit: ProjectBranchCommit, keys: Iterable[Key]
) -> dict[Key, str]:
    wanted = sorted(keys)
    found: dict[Key, str] = {}
    for start in range(0, len(wanted), _INLINE_LIMIT):
        found.update(
            ((kind, resource), fingerprint)
            for kind, resource, fingerprint in commit_tree(
                session,
                commit,
                columns=("resource_kind", "resource_id", "fingerprint"),
                keys=wanted[start : start + _INLINE_LIMIT],
            )
        )
    return found


def revert_committed_changes(
    session: Session,
    *,
    branch: ProjectBranch,
    actor_id: uuid.UUID | None,
    message: str,
    changes: Sequence[ProjectBranchChange] | None = None,
    commit: ProjectBranchCommit | None = None,
) -> dict[str, Any]:
    """``git revert``: a new child commit whose tree drops the reverted work.

    A commit's tree is cumulative and only the newest commit is promoted, so
    undoing committed work means writing a descendant whose tree no longer
    carries those entries; it supersedes just them. History is never
    rewritten: the reverted commit stays in the log, exactly like git.

    Passing ``commit`` reverts everything that commit introduced relative to
    its parent. Passing ``changes`` reverts those resources by name. A resource
    whose current committed fingerprint no longer matches what is being
    reverted is a conflict and refuses the whole call, rather than quietly
    discarding a newer commit's work.
    """

    from backend.modules.project_branches.branches import latest_branch_commit

    if branch.status != "active":
        raise ValueError("only an active branch can be reverted")
    message = message.strip()
    if not message:
        raise ValueError("revert message is required")
    head = latest_branch_commit(session, branch)
    if head is None:
        raise ValueError("nothing has been committed on this branch yet")
    # Only a snapshot head is read in full, to derive the first delta hash.
    if head.format == 1 and tree_exceeds(session, head, _INLINE_LIMIT):
        raise ValueError(
            "Use the background revert action with selected change IDs for this large commit"
        )

    targets: dict[Key, str | None] = {}
    if commit is not None:
        if commit.branch_id != branch.id:
            raise ValueError("branch commit not found")
        targets.update(_introduced(session, commit))
        if not targets:
            raise ValueError("that commit introduced nothing to revert")
    else:
        if not changes:
            raise ValueError("provide commit_id or change_ids to revert")
        for change in changes:
            if change.branch_id != branch.id:
                raise ValueError("branch change not found")
            targets[(change.resource_kind, change.resource_id)] = change.committed_fingerprint
    current = {
        (entry.resource_kind, entry.resource_id): entry
        for start in range(0, len(targets), _INLINE_LIMIT)
        for entry in commit_tree(session, head, keys=sorted(targets)[start : start + _INLINE_LIMIT])
    }

    conflicts: list[str] = []
    already: list[str] = []
    removed: list[Key] = []
    for key, fingerprint in targets.items():
        entry = current.get(key)
        if entry is None:
            already.append(f"{key[0]}:{key[1]}")
            continue
        if fingerprint is not None and entry.fingerprint != fingerprint:
            conflicts.append(entry.display_name)
            continue
        removed.append(key)
    if conflicts:
        raise ValueError(
            "these resources changed after the commit being reverted; commit or "
            f"unstage them first: {', '.join(sorted(conflicts))}"
        )
    if not removed:
        raise ValueError("nothing to revert: none of those resources are in the current commit")

    reverted_names = [current[key].display_name for key in removed]
    state = parent_state(session, head)
    new_commit = begin_commit(
        session, branch=branch, parent=head, message=message, actor_id=actor_id
    )
    for start in range(0, len(removed), _INLINE_LIMIT):
        state.remove(
            supersede(
                session,
                commit=new_commit,
                parent=head,
                keys=removed[start : start + _INLINE_LIMIT],
            )
        )
    finish_commit(session, new_commit, state)
    for change in session.exec(
        select(ProjectBranchChange)
        .where(ProjectBranchChange.branch_id == branch.id)
        .where(
            tuple_(
                col(ProjectBranchChange.resource_kind),
                col(ProjectBranchChange.resource_id),
            ).in_(removed)
        )
    ).all():
        change.committed_fingerprint = None
        # Staging survives a git revert, but here it would silently re-promote
        # the very thing just reverted on the next commit, so it is cleared and
        # the caller is told which resources were unstaged. A new version
        # number also keeps a standing stage all from covering it again.
        reset_on_write(change)
        session.add(change)
    session.flush()
    return {
        "commit": new_commit,
        "reverted": sorted(reverted_names),
        "already_absent": sorted(already),
        "promotes": state.count,
    }
