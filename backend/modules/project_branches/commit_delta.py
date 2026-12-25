"""Writing format 2 (delta) branch commits.

A commit costs O(changes): it inserts one entry per staged change and marks the
parent tree's entry for each changed or excluded resource as superseded at its
own seq. See ``commit_tree`` for how readers reassemble the tree.

``tree_fingerprint`` of a format 2 commit is the sum, modulo 2**256, of
``sha256(kind|id|fingerprint)`` over the tree's entries, written as 64 hex
digits. The sum does not depend on order, so a commit derives it from its
parent's by adding the written entries and subtracting the superseded ones.
The first delta commit over a format 1 parent hashes that snapshot once.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import bindparam, func, literal, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.sql.selectable import Subquery
from sqlmodel import Session

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchCommit,
    ProjectBranchCommitEntry,
)
from backend.modules.project_branches.commit_tree import ENTRY, Key, tree_subquery

_MODULUS = 1 << 256
_HASH_BATCH = 4096


def entry_hash(resource_kind: str, resource_id: uuid.UUID, fingerprint: str) -> int:
    digest = hashlib.sha256(f"{resource_kind}|{resource_id}|{fingerprint}".encode())
    return int.from_bytes(digest.digest(), "big")


@dataclass
class TreeState:
    """A tree's order-independent hash and size, maintained by delta."""

    total: int = 0
    count: int = 0

    def add(self, rows: Iterable[Sequence[Any]]) -> int:
        added = 0
        for kind, resource_id, fingerprint in rows:
            self.total = (self.total + entry_hash(kind, resource_id, fingerprint)) % _MODULUS
            added += 1
        self.count += added
        return added

    def remove(self, rows: Iterable[Sequence[Any]]) -> int:
        removed = 0
        for kind, resource_id, fingerprint in rows:
            self.total = (self.total - entry_hash(kind, resource_id, fingerprint)) % _MODULUS
            removed += 1
        self.count -= removed
        return removed

    @property
    def fingerprint(self) -> str:
        return f"{self.total:064x}"


def parent_state(
    session: Session,
    parent: ProjectBranchCommit | None,
    *,
    checkpoint: Callable[[], None] | None = None,
    progress: Callable[[str, int], None] | None = None,
) -> TreeState:
    """The parent's hash and size; a format 1 snapshot is hashed once, streamed."""

    if parent is None:
        return TreeState()
    if parent.format != 1:
        return TreeState(int(parent.tree_fingerprint, 16), int(parent.entry_count or 0))
    state = TreeState()
    tree = tree_subquery(parent)
    rows = session.execute(
        select(tree.c.resource_kind, tree.c.resource_id, tree.c.fingerprint).execution_options(
            stream_results=True, yield_per=_HASH_BATCH
        )
    )
    for index, row in enumerate(rows, start=1):
        if index % _HASH_BATCH == 1:
            if checkpoint:
                checkpoint()
            if progress:
                progress("freezing_commit", index)
        state.add((row,))
    if progress:
        progress("freezing_commit", state.count)
    return state


def begin_commit(
    session: Session,
    *,
    branch: ProjectBranch,
    parent: ProjectBranchCommit | None,
    message: str,
    actor_id: uuid.UUID | None,
) -> ProjectBranchCommit:
    """Insert the next commit of the branch's chain; ``finish_commit`` seals it."""

    base = None
    if parent is not None:
        base = parent.id if parent.format == 1 else parent.base_commit_id
    commit = ProjectBranchCommit(
        tenant_id=branch.tenant_id,
        project_id=branch.project_id,
        branch_id=branch.id,
        parent_commit_id=parent.id if parent is not None else None,
        message=message[:512],
        tree_fingerprint="0" * 64,
        seq=parent.seq + 1 if parent is not None else 1,
        format=2,
        entry_count=0,
        base_commit_id=base,
        created_by=actor_id,
    )
    session.add(commit)
    session.flush()
    return commit


def finish_commit(session: Session, commit: ProjectBranchCommit, state: TreeState) -> None:
    from backend.modules.project_branches.readiness_refresh import request_readiness_refresh

    commit.tree_fingerprint = state.fingerprint
    commit.entry_count = state.count
    session.add(commit)
    session.flush()
    # Readiness is kept per commit, so a merge re-checks only later changes.
    request_readiness_refresh(session, commit.branch_id)


def supersede(
    session: Session,
    *,
    commit: ProjectBranchCommit,
    parent: ProjectBranchCommit | None,
    keys: Sequence[Key],
) -> list[tuple[str, uuid.UUID, str]]:
    """Retire the parent tree's entries for ``keys`` at ``commit``; return them."""

    if parent is None or not keys:
        return []
    live = tree_subquery(parent, keys=keys)
    with project_branch_scope(commit.branch_id):
        rows = session.execute(
            update(ProjectBranchCommitEntry)
            .where(ENTRY.c.id.in_(select(live.c.id)))
            .values(superseded_seq=commit.seq)
            .returning(ENTRY.c.resource_kind, ENTRY.c.resource_id, ENTRY.c.fingerprint)
            .execution_options(synchronize_session=False)
        )
        return [(kind, resource_id, fingerprint) for kind, resource_id, fingerprint in rows]


def insert_entries(
    session: Session,
    *,
    branch: ProjectBranch,
    commit: ProjectBranchCommit,
    source: Subquery,
) -> list[tuple[str, uuid.UUID, str]]:
    """Write ``source`` rows as entries of ``commit``; return their hash inputs."""

    now = datetime.now(timezone.utc)
    with project_branch_scope(branch.id):
        rows = session.execute(
            insert(ProjectBranchCommitEntry)
            .from_select(
                [
                    "id",
                    "created_at",
                    "updated_at",
                    "tenant_id",
                    "commit_id",
                    "commit_seq",
                    "project_id",
                    "branch_id",
                    "resource_kind",
                    "resource_id",
                    "logical_resource_id",
                    "display_name",
                    "change_type",
                    "fingerprint",
                    "details",
                ],
                select(
                    func.gen_random_uuid(),
                    literal(now),
                    literal(now),
                    literal(branch.tenant_id),
                    literal(commit.id),
                    literal(commit.seq),
                    literal(branch.project_id),
                    bindparam("branch_id", branch.id),
                    source.c.resource_kind,
                    source.c.resource_id,
                    source.c.logical_resource_id,
                    source.c.display_name,
                    source.c.change_type,
                    source.c.fingerprint,
                    source.c.details,
                ),
            )
            .returning(ENTRY.c.resource_kind, ENTRY.c.resource_id, ENTRY.c.fingerprint)
        )
        return [(kind, resource_id, fingerprint) for kind, resource_id, fingerprint in rows]


__all__ = [
    "TreeState",
    "begin_commit",
    "entry_hash",
    "finish_commit",
    "insert_entries",
    "parent_state",
    "supersede",
]
