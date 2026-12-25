"""The deterministic, bounded sample a merge's verification reads.

Every read is a keyset seek from a pivot derived from the commit id, so the
same commit always yields the same sample, and no read scans a large branch:

- entities a copy-on-write edit changed (the commit's per-change entries);
- dedup canonicals (identity-resolution revision memberships and
  ``entity_merge_history`` keepers the branch recorded);
- entities with bundled relationships (``tabular_relationship_bundles``);
- entities with time series (``entity_timeseries_source_refs``);
- then any committed entity, until the sample is full;
- committed datatables and files.

A candidate read from a branch-labelled table may name a working copy or the
Main row it stands for; both are resolved through the commit's entries, so the
branch view reads the copy and the Main view the row it lands in. The ids a
dangling-reference check scopes itself to are the commit's entity and
relationship working copies (what a missing remap would leave behind) plus the
sample; every kind's working copies map ids in the compared values.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import and_, or_, select, text
from sqlalchemy.exc import OperationalError
from sqlmodel import Session

from backend.models.project_branches import ProjectBranch, ProjectBranchCommit
from backend.modules.project_branches.commit_tree import ENTRY, tree_subquery
from backend.modules.project_branches.main_references import (
    bounded_statement,
    is_statement_timeout,
)

_ZERO = uuid.UUID(int=0)
#: Share of the entity sample each weighted source may fill, in this order.
WEIGHTS: tuple[tuple[str, float], ...] = (
    ("edited", 0.25),
    ("dedup_canonical", 0.15),
    ("bundle_relationships", 0.15),
    ("time_series", 0.15),
)
#: Branch-labelled tables naming entities of interest: (table, entity column, filter).
_LABELLED_SOURCES: dict[str, tuple[tuple[str, str, str], ...]] = {
    "dedup_canonical": (
        (
            "entity_graph_revision_memberships",
            "canonical_entity_id",
            "canonical_entity_id <> member_entity_id",
        ),
        ("entity_merge_history", "keeper_entity_id", "TRUE"),
    ),
    "bundle_relationships": (("tabular_relationship_bundles", "source_entity_id", "TRUE"),),
    "time_series": (("entity_timeseries_source_refs", "entity_id", "TRUE"),),
}
#: A candidate seek on a large table that exceeds this is left out, and said so.
SEEK_TIMEOUT_MS = 2_000


@dataclass(frozen=True)
class SampledEntity:
    #: The id the branch reads (a working copy for an edited Main entity).
    branch_id: uuid.UUID
    #: The id Main reads after the merge.
    main_id: uuid.UUID
    reason: str


@dataclass
class VerificationSample:
    entities: list[SampledEntity] = field(default_factory=list)
    #: (branch id, Main id) of committed datatables and files.
    datatables: list[tuple[uuid.UUID, uuid.UUID]] = field(default_factory=list)
    files: list[tuple[uuid.UUID, uuid.UUID]] = field(default_factory=list)
    #: Working copy id -> Main id, every kind the sample met.
    copies: dict[uuid.UUID, uuid.UUID] = field(default_factory=dict)
    #: Ids the dangling-reference check is scoped to.
    reference_ids: list[uuid.UUID] = field(default_factory=list)
    #: The commit had more working copies than ``reference_ids`` holds.
    reference_ids_limited: bool = False
    #: Candidate seeks that timed out, by source.
    skipped_sources: list[str] = field(default_factory=list)
    #: Candidates each weighted source found (an entity is sampled once, for
    #: the first source that found it).
    candidates: dict[str, int] = field(default_factory=dict)

    def by_reason(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for entity in self.entities:
            counts[entity.reason] = counts.get(entity.reason, 0) + 1
        return counts


def pivot_for(commit: ProjectBranchCommit) -> uuid.UUID:
    return uuid.UUID(hashlib.sha256(str(commit.id).encode()).hexdigest()[:32])


def select_sample(
    session: Session,
    *,
    branch: ProjectBranch,
    commit: ProjectBranchCommit,
    size: int,
    assets: int = 20,
    reference_limit: int = 5_000,
) -> VerificationSample:
    sample = VerificationSample()
    pivot = pivot_for(commit)
    chosen: dict[uuid.UUID, SampledEntity] = {}

    def take(reason: str, pairs: Iterable[tuple[uuid.UUID, uuid.UUID]], quota: int) -> None:
        for branch_id, main_id in pairs:
            if len(chosen) >= size or quota <= 0:
                return
            if main_id not in chosen:
                chosen[main_id] = SampledEntity(branch_id, main_id, reason)
                quota -= 1

    for reason, share in WEIGHTS:
        quota = max(1, int(size * share))
        if reason == "edited":
            rows = _tree_page(session, commit, "entity", pivot, quota, edited=True)
            pairs = [(row.resource_id, row.logical_resource_id) for row in rows]
        else:
            ids = _labelled_ids(session, branch, reason, pivot, quota * 2, sample)
            pairs = _resolve(session, commit, ids)
        sample.candidates[reason] = len(pairs)
        sample.copies.update({copy: main for copy, main in pairs if copy != main})
        take(reason, pairs, quota)
    if len(chosen) < size:
        rows = _tree_page(session, commit, "entity", pivot, size)
        take("committed", ((row.resource_id, row.logical_resource_id) for row in rows), size)
    sample.entities = list(chosen.values())
    for kind, target in (("datatable", sample.datatables), ("file", sample.files)):
        for row in _tree_page(session, commit, kind, pivot, assets):
            target.append((row.resource_id, row.logical_resource_id))
            if row.resource_id != row.logical_resource_id:
                sample.copies[row.resource_id] = row.logical_resource_id
    copies = _working_copies(session, commit, reference_limit + 1)
    sample.reference_ids_limited = len(copies) > reference_limit
    sample.copies.update((copy, main) for _kind, copy, main in copies[:reference_limit])
    scoped = {
        copy for kind, copy, _ in copies[:reference_limit] if kind in ("entity", "relationship")
    }
    scoped.update(entity.branch_id for entity in sample.entities)
    scoped.update(entity.main_id for entity in sample.entities)
    sample.reference_ids = sorted(scoped)
    return sample


def _tree_page(
    session: Session,
    commit: ProjectBranchCommit,
    kind: str,
    pivot: uuid.UUID,
    limit: int,
    *,
    edited: bool = False,
) -> list[Any]:
    """Up to ``limit`` live entries of ``kind`` from ``pivot``, wrapping once."""

    where: Any = and_(ENTRY.c.resource_kind == kind, ENTRY.c.change_type != "deleted")
    if edited:
        where = and_(where, ENTRY.c.resource_id != ENTRY.c.logical_resource_id)
    rows: list[Any] = []
    for after in (pivot, _ZERO):
        if len(rows) >= limit:
            break
        tree = tree_subquery(
            commit,
            name="verification_tree",
            after_key=(kind, after),
            limit=limit,
            per_change_only=edited,
            where=where,
        )
        statement = (
            select(tree.c.resource_id, tree.c.logical_resource_id)
            .order_by(tree.c.resource_kind, tree.c.resource_id)
            .limit(limit)
        )
        seen = {row.resource_id for row in rows}
        rows.extend(row for row in session.execute(statement) if row.resource_id not in seen)
    return rows[:limit]


def _labelled_ids(
    session: Session,
    branch: ProjectBranch,
    reason: str,
    pivot: uuid.UUID,
    limit: int,
    sample: VerificationSample,
) -> list[uuid.UUID]:
    found: list[uuid.UUID] = []
    seeks = [
        (table, column, extra, comparison)
        for table, column, extra in _LABELLED_SOURCES[reason]
        for comparison in (">", "<=")
    ]
    for table, column, extra, comparison in seeks:
        if len(found) >= limit:
            break
        statement = text(
            f"SELECT DISTINCT picked.id FROM (SELECT {column} AS id FROM {table} "
            "WHERE project_id = :project AND project_branch_id = :branch "
            f"AND {column} IS NOT NULL AND {column} {comparison} :pivot AND {extra} "
            f"ORDER BY {column} LIMIT :limit) picked"
        )
        params = {"project": branch.project_id, "branch": branch.id, "pivot": pivot}
        try:
            with bounded_statement(session, SEEK_TIMEOUT_MS):
                rows = session.execute(statement, {**params, "limit": limit}).scalars().all()
        except OperationalError as exc:
            if not is_statement_timeout(exc):
                raise
            sample.skipped_sources.append(f"{reason}:{table}")
            continue
        found.extend(value for value in sorted(rows) if value not in found)
    return found[:limit]


def _resolve(
    session: Session, commit: ProjectBranchCommit, ids: list[uuid.UUID]
) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """(branch id, Main id) for ids that may name a working copy or its Main row."""

    if not ids:
        return []
    tree = tree_subquery(
        commit,
        name="verification_copies",
        per_change_only=True,
        where=and_(
            ENTRY.c.resource_kind == "entity",
            ENTRY.c.resource_id != ENTRY.c.logical_resource_id,
            or_(ENTRY.c.resource_id.in_(ids), ENTRY.c.logical_resource_id.in_(ids)),
        ),
    )
    pairs = {
        row.logical_resource_id: row.resource_id
        for row in session.execute(select(tree.c.resource_id, tree.c.logical_resource_id))
    }
    by_copy = {copy: main for main, copy in pairs.items()}
    resolved: list[tuple[uuid.UUID, uuid.UUID]] = []
    for entity_id in ids:
        if entity_id in by_copy:
            resolved.append((entity_id, by_copy[entity_id]))
        else:
            resolved.append((pairs.get(entity_id, entity_id), entity_id))
    return resolved


def _working_copies(
    session: Session, commit: ProjectBranchCommit, limit: int
) -> list[tuple[str, uuid.UUID, uuid.UUID]]:
    """(kind, copy id, Main id) of the commit's working copies, every kind."""

    tree = tree_subquery(
        commit,
        name="verification_working_copies",
        per_change_only=True,
        where=ENTRY.c.resource_id != ENTRY.c.logical_resource_id,
    )
    statement = (
        select(tree.c.resource_kind, tree.c.resource_id, tree.c.logical_resource_id)
        .order_by(tree.c.resource_kind, tree.c.resource_id)
        .limit(limit)
    )
    return [
        (row.resource_kind, row.resource_id, row.logical_resource_id)
        for row in session.execute(statement)
    ]


__all__ = ["SampledEntity", "VerificationSample", "pivot_for", "select_sample"]
