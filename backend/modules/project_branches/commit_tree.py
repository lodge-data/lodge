"""The one reader of branch commit trees.

A commit's tree is every resource it would promote. Format 1 commits store the
whole tree under their ``commit_id``. Format 2 commits store only what they
changed: an entry written by the commit with ``seq = s`` carries
``commit_seq = s`` and stays live until a later commit of the same branch
replaces or excludes it by setting ``superseded_seq``. The tree of format 2
commit ``s`` is therefore

* the branch's base snapshot (its last format 1 commit, if any) without the
  entries superseded at or before ``s``, plus
* the branch's delta entries with ``commit_seq <= s`` not superseded by ``s``.

The base snapshot is read in place rather than restamped with a seq: restamping
would rewrite every entry of the largest existing trees once, which on a
multi-million-entry branch costs about as much as the full copy this format
removes. Both inputs are seekable by resource key (the snapshot's unique key and
``uq_project_branch_commit_entries_delta``), so a keyset page or a key lookup
bounds each input before the union.

Every reader goes through this module; a contract test rejects direct
``commit_id`` reads of the entry table elsewhere.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from typing import Any

from sqlalchemy import Integer, Table, bindparam, func, or_, select, text, tuple_, union_all
from sqlalchemy.dialects import postgresql
from sqlalchemy.engine.interfaces import BindTyping
from sqlalchemy.orm import aliased
from sqlalchemy.sql import Select
from sqlalchemy.sql.selectable import CompoundSelect, Subquery
from sqlmodel import Session, col

from backend.models.project_branches import (
    PER_CHANGE_ENTRY_SQL,
    ProjectBranchCommit,
    ProjectBranchCommitEntry,
)

ENTRY: Table = ProjectBranchCommitEntry.__table__  # type: ignore[attr-defined]
TREE_KEY = (ENTRY.c.resource_kind, ENTRY.c.resource_id)
# ``text()`` needs ``:name`` placeholders without ``::TYPE`` bind casts.
_NAMED = postgresql.dialect(paramstyle="named")
_NAMED.bind_typing = BindTyping.NONE

Key = tuple[str, uuid.UUID]


def _inputs(commit: ProjectBranchCommit, *, prefix: str, unique: bool) -> list[Select]:
    def param(name: str, value: Any, type_: Any = None) -> Any:
        return bindparam(f"{prefix}_{name}", value, type_=type_, unique=unique)

    if commit.format == 1:
        return [select(ENTRY).where(ENTRY.c.commit_id == param("commit", commit.id))]
    seq = param("seq", commit.seq, Integer)
    live = or_(ENTRY.c.superseded_seq.is_(None), ENTRY.c.superseded_seq > seq)
    delta = select(ENTRY).where(
        ENTRY.c.branch_id == param("branch", commit.branch_id),
        ENTRY.c.commit_seq.is_not(None),
        ENTRY.c.commit_seq <= seq,
        live,
    )
    if commit.base_commit_id is None:
        return [delta]
    base = select(ENTRY).where(ENTRY.c.commit_id == param("base", commit.base_commit_id), live)
    return [base, delta]


def tree_select(
    commit: ProjectBranchCommit,
    *,
    keys: Iterable[Key] | None = None,
    after_key: Key | None = None,
    limit: int | None = None,
    prefix: str = "tree",
    unique: bool = True,
    per_change_only: bool = False,
    where: Any = None,
) -> Select | CompoundSelect:
    """All entry columns of ``commit``'s tree, optionally restricted per input.

    ``keys`` restricts to those resources; ``after_key``/``limit`` bound each
    input to the next keyset page, so the union never scans past it. With a
    ``limit`` the caller still orders and limits the union itself.
    ``per_change_only`` keeps the entries a merge applies one by one (edits of
    Main rows, deletions, non-graph resources), read through their partial
    indexes; branch-created entities and relationships are left out.
    ``where`` is an extra predicate over entry columns, applied to each input.
    """

    restricted = []
    wanted = None if keys is None else list(keys)
    for part in _inputs(commit, prefix=prefix, unique=unique):
        if per_change_only:
            # Spelled exactly as the partial indexes' predicate so they apply.
            part = part.where(text(PER_CHANGE_ENTRY_SQL))
        if where is not None:
            part = part.where(where)
        if wanted is not None:
            part = part.where(tuple_(*TREE_KEY).in_(wanted))
        if after_key is not None:
            part = part.where(tuple_(*TREE_KEY) > after_key)
        if limit is not None:
            part = part.order_by(*TREE_KEY).limit(limit)
        restricted.append(part)
    return restricted[0] if len(restricted) == 1 else union_all(*restricted)


def tree_subquery(
    commit: ProjectBranchCommit, name: str = "commit_tree", **kwargs: Any
) -> Subquery:
    return tree_select(commit, **kwargs).subquery(name)


def tree_sql(
    commit: ProjectBranchCommit,
    *,
    prefix: str = "tree",
    per_change_only: bool = False,
    where: Any = None,
) -> tuple[str, dict[str, Any]]:
    """``commit``'s tree as a parenthesized SQL relation for ``text()`` statements.

    Use it as ``FROM {sql} AS entry``; merge the returned parameters into the
    statement's own. Two trees in one statement need distinct prefixes.
    ``where`` is applied to each input, as in ``tree_select``.
    """

    compiled = tree_select(
        commit, prefix=prefix, unique=False, per_change_only=per_change_only, where=where
    ).compile(dialect=_NAMED)
    return f"({compiled})", dict(compiled.params)


def commit_tree(
    session: Session,
    commit: ProjectBranchCommit,
    *,
    columns: Sequence[str] | None = None,
    keys: Iterable[Key] | None = None,
    after_key: Key | None = None,
    limit: int | None = None,
    where: Any = None,
) -> list[Any]:
    """Effective entries of ``commit`` in resource-key order.

    Without ``columns`` the rows are ``ProjectBranchCommitEntry`` instances;
    with them, tuples of those columns.
    """

    keys = None if keys is None else list(keys)
    if keys == []:
        return []
    tree = tree_subquery(commit, keys=keys, after_key=after_key, limit=limit, where=where)
    if columns is None:
        entry = aliased(ProjectBranchCommitEntry, tree)
        statement: Any = select(entry).order_by(col(entry.resource_kind), col(entry.resource_id))
    else:
        statement = select(*(tree.c[name] for name in columns)).order_by(
            tree.c.resource_kind, tree.c.resource_id
        )
    if limit is not None:
        statement = statement.limit(limit)
    if columns is None:
        return list(session.execute(statement).scalars().all())
    return [tuple(row) for row in session.execute(statement)]


def written_entries(session: Session, commit: ProjectBranchCommit) -> list[Any]:
    """(kind, id, fingerprint) rows this commit itself wrote.

    For a format 1 snapshot that is its whole tree; callers bound it first.
    """

    columns = (ENTRY.c.resource_kind, ENTRY.c.resource_id, ENTRY.c.fingerprint)
    if commit.format == 1:
        return [
            tuple(row)
            for row in session.execute(select(*columns).where(ENTRY.c.commit_id == commit.id))
        ]
    return [
        tuple(row)
        for row in session.execute(
            select(*columns).where(
                ENTRY.c.branch_id == commit.branch_id, ENTRY.c.commit_seq == commit.seq
            )
        )
    ]


def entries_except_kinds(
    session: Session, commit: ProjectBranchCommit, kinds: Sequence[str]
) -> list[Any]:
    """The tree's entries of every kind but ``kinds``, as ``commit_tree`` rows."""

    return commit_tree(session, commit, where=ENTRY.c.resource_kind.notin_(list(kinds)))


def entries_of_kinds(
    session: Session,
    commit: ProjectBranchCommit,
    kinds: Sequence[str],
    *,
    columns: Sequence[str] | None = None,
) -> list[Any]:
    """The tree's entries of ``kinds`` only, as ``commit_tree`` rows."""

    return commit_tree(
        session, commit, columns=columns, where=ENTRY.c.resource_kind.in_(list(kinds))
    )


def written_keys(session: Session, commit_ids: Sequence[uuid.UUID]) -> set[Key]:
    """Resources the given delta commits wrote entries for, by their ``commit_id``."""

    if not commit_ids:
        return set()
    rows = session.execute(select(*TREE_KEY).where(ENTRY.c.commit_id.in_(list(commit_ids))))
    return {(kind, resource_id) for kind, resource_id in rows}


def superseded_keys(session: Session, branch_id: uuid.UUID, after_seq: int, seq: int) -> set[Key]:
    """Resources whose entry a commit ``after_seq < s <= seq`` of the branch retired.

    A retired entry was replaced (the replacing commit wrote the same key) or
    excluded. Read through ``ix_project_branch_commit_entries_superseded``.
    """

    rows = session.execute(
        select(*TREE_KEY).where(
            ENTRY.c.branch_id == branch_id,
            ENTRY.c.superseded_seq.is_not(None),
            ENTRY.c.superseded_seq > after_seq,
            ENTRY.c.superseded_seq <= seq,
        )
    )
    return {(kind, resource_id) for kind, resource_id in rows}


def resource_entry_history(
    session: Session, branch_id: uuid.UUID, resource_kind: str, resource_ids: Sequence[uuid.UUID]
) -> list[tuple[uuid.UUID, str, Any]]:
    """Every committed entry of these resources on the branch, newest first per resource."""

    if not resource_ids:
        return []
    return [
        (row.resource_id, row.fingerprint, row.created_at)
        for row in session.execute(
            select(ENTRY.c.resource_id, ENTRY.c.fingerprint, ENTRY.c.created_at)
            .where(
                ENTRY.c.branch_id == branch_id,
                ENTRY.c.resource_kind == resource_kind,
                ENTRY.c.resource_id.in_(list(resource_ids)),
            )
            .order_by(ENTRY.c.resource_id, ENTRY.c.created_at.desc())
        )
    ]


def tree_exceeds(session: Session, commit: ProjectBranchCommit, limit: int) -> bool:
    """Whether the tree holds more than ``limit`` entries, reading at most one more."""

    tree = tree_subquery(commit)
    return session.execute(select(tree.c.id).offset(limit).limit(1)).first() is not None


def commit_entry_counts(
    session: Session, commits: Sequence[ProjectBranchCommit]
) -> dict[uuid.UUID, int]:
    """Tree sizes: stored for format 2, counted for format 1 snapshots."""

    counts = {c.id: int(c.entry_count or 0) for c in commits if c.format != 1}
    snapshots = [c.id for c in commits if c.format == 1]
    if snapshots:
        rows = session.execute(
            select(ENTRY.c.commit_id, func.count())
            .where(ENTRY.c.commit_id.in_(snapshots))
            .group_by(ENTRY.c.commit_id)
        )
        counts.update({commit_id: int(count) for commit_id, count in rows})
        counts.update({commit_id: 0 for commit_id in snapshots if commit_id not in counts})
    return counts


__all__ = [
    "commit_entry_counts",
    "commit_tree",
    "entries_except_kinds",
    "entries_of_kinds",
    "superseded_keys",
    "tree_exceeds",
    "tree_select",
    "tree_sql",
    "tree_subquery",
    "written_entries",
    "written_keys",
]
