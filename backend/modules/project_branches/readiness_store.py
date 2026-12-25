"""Merge readiness stored per branch and re-checked by delta (P8).

A merge's readiness verdict walks the whole commit tree, which for a
multi-million-entry branch takes hours. :func:`stored_branch_checks` keeps the
last passing verdict (``project_branch_readiness``) with the watermark it was
read at, and the next check of the same or a later commit of the branch
re-evaluates only the entries whose verdict could have changed:

- entries the commits since then wrote or retired (``written_keys``,
  ``superseded_keys``);
- entries whose resource, logical resource, working copy or endpoint the
  readiness log (``project_branch_readiness_log``) shows touched since the
  watermark, in Main or in the branch;
- every non-graph entry (few, and their checks read tables the log does not
  cover).

Every other entry passed at the watermark and nothing it depends on changed,
so it still passes; the stored conflicts (all auto-skippable, since only a
passing verdict is stored) carry over. Checks that read the whole branch run
again, with tombstone dependencies limited to the re-evaluated tombstones. The
per-entry checks are the full check's own (``_regular_checks_for_entries``), so
the two cannot disagree about an entry. Without a usable stored verdict (none,
another branch's commit, a snapshot commit since, an expired log, no log
triggers, or most of the tree touched) the full check runs and, when it passes,
is stored.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import bindparam, func, text
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.migrations.readiness_log_triggers import (
    LOGGED_TABLES,
    TRIGGER_PREFIX,
    install_statements,
)
from backend.models.base import utcnow
from backend.models.project_branch_readiness import ProjectBranchReadiness
from backend.models.project_branches import ProjectBranch, ProjectBranchCommit
from backend.modules.project_branches.branch_check_batches import (
    CHECK_BATCH_SIZE,
    finish_report,
    merge_checks,
)
from backend.modules.project_branches.branch_checks_global import (
    branch_global_checks,
    conflict_check,
)
from backend.modules.project_branches.branch_checks_regular import _regular_checks_for_entries
from backend.modules.project_branches.branch_conflicts import BranchConflict
from backend.modules.project_branches.branches import latest_branch_commit
from backend.modules.project_branches.commit_tree import (
    ENTRY,
    commit_entry_counts,
    commit_tree,
    entries_except_kinds,
    superseded_keys,
    written_keys,
)

FullCheck = Callable[..., tuple[dict[str, Any], list[BranchConflict]]]
#: A stored verdict older than this is not reused, and log rows older are pruned.
RETENTION = timedelta(days=7)
#: Re-evaluating more than this share of the tree runs the full check instead.
FULL_CHECK_SHARE = 0.5
_GRAPH = ("entity", "relationship")
_PRUNE_BATCH = 10_000
_UUIDS = ARRAY(UUID(as_uuid=True))
_CONFLICT_CHECKS = {"relationship": "relationship_live_conflicts"}
#: Checks every re-check computes again in full (``branch_global_checks``).
RECOMPUTED_CHECKS = frozenset(
    {
        "runs_settled",
        "archived_entity_overlays",
        "mapping_reference_dependencies",
        "all_changes_committed",
    }
)


@dataclass(frozen=True)
class Watermark:
    """Where in the log a verdict was read: every row after it is a change."""

    log_seq: int
    snapshot: str
    own_xid: int | None


def take_watermark(session: Session) -> Watermark:
    """Read before the checks: the log position and the snapshot they will see."""

    snapshot, own_xid, log_seq = session.execute(
        text(
            "SELECT pg_current_snapshot()::text, pg_current_xact_id_if_assigned()::text, "
            "(SELECT coalesce(max(seq), 0) FROM project_branch_readiness_log)"
        )
    ).one()
    return Watermark(int(log_seq), str(snapshot), int(own_xid) if own_xid else None)


def install_readiness_log_triggers(session: Session) -> None:
    for statement in install_statements(LOGGED_TABLES):
        session.execute(text(statement))


def readiness_log_installed(session: Session) -> bool:
    count = session.execute(
        text(
            "SELECT count(*) FROM pg_trigger trigger JOIN pg_class rel ON rel.oid = "
            "trigger.tgrelid WHERE trigger.tgname LIKE :prefix AND rel.relname = ANY(:tables) "
            "AND NOT trigger.tgisinternal"
        ),
        {"prefix": f"{TRIGGER_PREFIX}_%", "tables": [spec.table for spec in LOGGED_TABLES]},
    ).scalar_one()
    return int(count) == 3 * len(LOGGED_TABLES)


def stored_branch_checks(
    session: Session,
    branch: ProjectBranch,
    *,
    full_check: FullCheck,
    checkpoint: Callable[[], None] | None = None,
    publish_progress: Callable[[str, int, int, int], None] | None = None,
    include_absent_deletion_conflicts: bool = True,
) -> tuple[dict[str, Any], list[BranchConflict]]:
    """The readiness verdict of the branch's latest commit, re-checked by delta when possible."""

    def full() -> tuple[dict[str, Any], list[BranchConflict]]:
        return full_check(
            session,
            branch,
            checkpoint=checkpoint,
            publish_progress=publish_progress,
            include_absent_deletion_conflicts=include_absent_deletion_conflicts,
        )

    commit = latest_branch_commit(session, branch)
    # Already-absent tombstones are conflicts only the bulk path reports; the
    # merges ask without them, and only that verdict is stored.
    if commit is None or include_absent_deletion_conflicts or not readiness_log_installed(session):
        return full()
    mark = take_watermark(session)
    stored = session.get(ProjectBranchReadiness, branch.id)
    entries = _affected_entries(session, branch, commit, stored) if stored else None
    if entries is None or stored is None:
        report, conflicts = full()
        mode: dict[str, Any] = {"mode": "full"}
    else:
        report, conflicts = _recheck(
            session, branch, commit, stored, entries, checkpoint, publish_progress
        )
        mode = {"mode": "incremental", "from_commit_id": str(stored.commit_id)}
        mode["rechecked"] = len(entries)
    if storable(report):
        _store(session, branch, commit, mark, conflicts)
    return {**report, "readiness": mode}, conflicts


def storable(report: dict[str, Any]) -> bool:
    """Whether a verdict can be re-checked by delta: its per-entry checks all passed.

    The checks in ``RECOMPUTED_CHECKS`` read the whole branch and run again on
    every re-check, so their failure (a materialization still running at
    commit time) does not stop the per-entry results from being stored.
    """

    return all(
        check["status"] == "passed" or check["name"] in RECOMPUTED_CHECKS
        for check in report.get("checks", [])
    )


def _affected_entries(
    session: Session,
    branch: ProjectBranch,
    commit: ProjectBranchCommit,
    stored: ProjectBranchReadiness,
) -> list[Any] | None:
    """Entries of ``commit`` whose verdict may differ from the stored one; None: check all."""

    base = session.get(ProjectBranchCommit, stored.commit_id)
    if base is None or base.branch_id != branch.id or stored.verified_at < utcnow() - RETENTION:
        return None
    if commit.id == base.id:
        delta: set[tuple[str, uuid.UUID]] = set()
    elif (
        commit.format == 2
        and commit.seq > base.seq
        and commit.base_commit_id == (base.id if base.format == 1 else base.base_commit_id)
    ):
        commits = session.exec(
            select(ProjectBranchCommit.id).where(
                ProjectBranchCommit.branch_id == branch.id,
                col(ProjectBranchCommit.seq) > base.seq,
                col(ProjectBranchCommit.seq) <= commit.seq,
            )
        ).all()
        delta = written_keys(session, list(commits)) | superseded_keys(
            session, branch.id, base.seq, commit.seq
        )
    else:
        return None
    touched = _touched_ids(session, branch.project_id, stored) | {key[1] for key in delta}
    touched = _with_copies(session, branch.id, touched)
    touched |= _endpoints(session, touched)
    touched = _with_copies(session, branch.id, touched)
    touched |= _relationships_at(session, branch.id, touched)
    touched |= {row_id for kind, row_id in delta if kind in _GRAPH}
    found: dict[tuple[str, uuid.UUID], Any] = {}
    # Main ingest can log hundreds of thousands of ids between two checks, and
    # few of them are in the tree: one semi-join finds those, where key-list
    # lookups cost a round trip per few thousand ids. Non-graph entries,
    # including the delta's, are all re-evaluated below.
    if touched:
        wanted = select(func.unnest(bindparam("touched_ids", list(touched), type_=_UUIDS)))
        graph = ENTRY.c.resource_kind.in_(_GRAPH) & ENTRY.c.resource_id.in_(wanted)
        for entry in commit_tree(session, commit, where=graph):
            found[(entry.resource_kind, entry.resource_id)] = entry
    for entry in entries_except_kinds(session, commit, _GRAPH):
        found[(entry.resource_kind, entry.resource_id)] = entry
    total = commit_entry_counts(session, [commit]).get(commit.id, 0)
    if total and len(found) > FULL_CHECK_SHARE * total and len(found) > CHECK_BATCH_SIZE:
        return None
    return [found[key] for key in sorted(found, key=lambda key: (key[0], str(key[1])))]


def _touched_ids(
    session: Session, project_id: uuid.UUID, stored: ProjectBranchReadiness
) -> set[uuid.UUID]:
    """Ids the log recorded after ``stored``'s watermark, for the project."""

    snapshot = "CAST(:snapshot AS pg_snapshot)"
    rows = session.execute(
        text(
            "SELECT DISTINCT unnest(ids) FROM project_branch_readiness_log "
            "WHERE project_id = :project AND seq > :seq "
            "UNION SELECT DISTINCT unnest(ids) FROM project_branch_readiness_log "
            "WHERE project_id = :project AND seq <= :seq "
            f"AND xact_id >= pg_snapshot_xmin({snapshot})::text::bigint "
            f"AND NOT pg_visible_in_snapshot(xact_id::text::xid8, {snapshot}) "
            "AND xact_id IS DISTINCT FROM :own"
        ),
        {
            "project": project_id,
            "seq": stored.log_seq,
            "snapshot": stored.snapshot,
            "own": stored.own_xid,
        },
    )
    return {row_id for (row_id,) in rows}


def _with_copies(session: Session, branch_id: uuid.UUID, ids: set[uuid.UUID]) -> set[uuid.UUID]:
    """``ids`` plus the branch's working copies of them and the rows they copy."""

    if not ids:
        return ids
    rows = session.execute(
        text(
            "SELECT resource_id, logical_resource_id FROM project_branch_changes "
            "WHERE branch_id = :branch AND (resource_id = ANY(:ids) OR ("
            "resource_kind IN ('entity', 'relationship') AND logical_resource_id = ANY(:ids)))"
        ).bindparams(bindparam("ids", type_=_UUIDS)),
        {"branch": branch_id, "ids": list(ids)},
    )
    return ids | {value for row in rows for value in row}


def _endpoints(session: Session, ids: set[uuid.UUID]) -> set[uuid.UUID]:
    """The entities the relationships among ``ids`` join, in any branch."""

    if not ids:
        return set()
    rows = session.execute(
        text(
            "SELECT from_entity_id, to_entity_id FROM entity_relationships WHERE id = ANY(:ids)"
        ).bindparams(bindparam("ids", type_=_UUIDS)),
        {"ids": list(ids)},
    )
    return {value for row in rows for value in row}


def _relationships_at(
    session: Session, branch_id: uuid.UUID, ids: set[uuid.UUID]
) -> set[uuid.UUID]:
    """The branch's relationships with an endpoint among ``ids``."""

    if not ids:
        return set()
    rows = session.execute(
        text(
            "SELECT id FROM entity_relationships WHERE project_branch_id = :branch "
            "AND (from_entity_id = ANY(:ids) OR to_entity_id = ANY(:ids))"
        ).bindparams(bindparam("ids", type_=_UUIDS)),
        {"branch": branch_id, "ids": list(ids)},
    )
    return {row_id for (row_id,) in rows}


def _recheck(
    session: Session,
    branch: ProjectBranch,
    commit: ProjectBranchCommit,
    stored: ProjectBranchReadiness,
    entries: list[Any],
    checkpoint: Callable[[], None] | None,
    publish_progress: Callable[[str, int, int, int], None] | None,
) -> tuple[dict[str, Any], list[BranchConflict]]:
    merged: dict[str, dict[str, Any]] = {}
    conflicts: list[BranchConflict] = []
    with project_branch_scope(branch.id):
        pages = [
            entries[start : start + CHECK_BATCH_SIZE]
            for start in range(0, len(entries), CHECK_BATCH_SIZE)
        ] or [[]]
        done = 0
        for page in pages:
            if checkpoint is not None:
                checkpoint()
            report, found = _regular_checks_for_entries(
                session, branch, commit, page, include_global_checks=False
            )
            merge_checks(merged, report["checks"])
            conflicts.extend(found)
            done += len(page)
            if publish_progress is not None:
                publish_progress("checks", done, len(entries), done)
        rechecked = {(entry.resource_kind, entry.resource_id) for entry in entries}
        kept: dict[str, list[BranchConflict]] = {}
        for row in stored.conflicts:
            conflict = _conflict(row)
            if (conflict.resource_kind, conflict.resource_id) not in rechecked:
                kept.setdefault(row["check"], []).append(conflict)
        for name, rows in kept.items():
            merge_checks(merged, [conflict_check(name, rows, passed_detail="", failed_detail="")])
            conflicts.extend(rows)
        deleted = [
            entry.resource_id
            for entry in entries
            if entry.resource_kind == "entity" and entry.change_type == "deleted"
        ]
        merged.update(branch_global_checks(session, branch, commit, deleted_entity_ids=deleted))
        total = commit_entry_counts(session, [commit]).get(commit.id, 0)
        return finish_report(session, branch, commit, merged, conflicts, total)


def _conflict(row: dict[str, Any]) -> BranchConflict:
    return BranchConflict(
        change_id=uuid.UUID(row["change_id"]) if row.get("change_id") else None,
        resource_kind=row["kind"],
        resource_id=uuid.UUID(row["resource_id"]),
        display_name=row["name"],
        reason=row["reason"],
        detail=row["detail"],
    )


def _store(
    session: Session,
    branch: ProjectBranch,
    commit: ProjectBranchCommit,
    mark: Watermark,
    conflicts: list[BranchConflict],
) -> None:
    rows = [
        {
            **conflict.as_row(),
            "check": _CONFLICT_CHECKS.get(conflict.resource_kind, "table_live_conflicts"),
        }
        for conflict in conflicts
    ]
    # One row per branch; a verdict of an older commit never replaces a newer
    # one (a merge and a refresh can check the same branch at once).
    session.execute(
        text(
            "INSERT INTO project_branch_readiness AS stored (branch_id, commit_id, log_seq, "
            "snapshot, own_xid, conflicts, verified_at) VALUES (:branch, :commit, :log_seq, "
            ":snapshot, :own_xid, CAST(:conflicts AS jsonb), now()) "
            "ON CONFLICT (branch_id) DO UPDATE SET commit_id = excluded.commit_id, "
            "log_seq = excluded.log_seq, snapshot = excluded.snapshot, "
            "own_xid = excluded.own_xid, conflicts = excluded.conflicts, "
            "verified_at = excluded.verified_at WHERE (SELECT seq FROM project_branch_commits "
            "WHERE id = stored.commit_id) <= :seq"
        ),
        {
            "branch": branch.id,
            "commit": commit.id,
            "log_seq": mark.log_seq,
            "snapshot": mark.snapshot,
            "own_xid": mark.own_xid,
            "conflicts": json.dumps(rows),
            "seq": commit.seq,
        },
    )
    cached = session.get(ProjectBranchReadiness, branch.id)
    if cached is not None:
        session.expire(cached)
    session.execute(
        text(
            "DELETE FROM project_branch_readiness_log WHERE seq IN (SELECT seq FROM "
            "project_branch_readiness_log WHERE created_at < :before ORDER BY created_at "
            "LIMIT :limit)"
        ),
        {"before": utcnow() - RETENTION, "limit": _PRUNE_BATCH},
    )


__all__ = [
    "FULL_CHECK_SHARE",
    "RECOMPUTED_CHECKS",
    "RETENTION",
    "Watermark",
    "install_readiness_log_triggers",
    "readiness_log_installed",
    "storable",
    "stored_branch_checks",
    "take_watermark",
]
