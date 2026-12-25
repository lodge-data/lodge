"""Copy-on-write edits applied at the flip, re-checked against Main.

Readiness verified that every edited Main row still matched its branch point,
but the pre-flip batches run for minutes to hours after it, and Main keeps
taking writes. An edit applied over a Main row changed since then would
silently discard that change. The flip therefore applies edits only to rows
readiness saw:

- Graph edits are applied set-based with ``age(main.xmin) > span``: a row
  version older than the readiness watermark (``LayeredState.readiness_xid``)
  is the version readiness read. The guard is evaluated on the version the
  UPDATE locks, so a Main write that commits after the check but before the
  update is excluded too. Rows the guard skips are locked and compared with
  their recorded branch point; a row whose content is unchanged (a relabel, an
  ``updated_at`` bump, a materialization rerun that only restamped its run
  provenance) is applied, a changed or deleted one fails the flip with
  :class:`FlipDiverged` and the merge hands the branch back.
- Run provenance (``RUN_PROVENANCE_COLUMNS``) is merged three-way: Main keeps
  its own stamp unless the branch restamped the row itself, so a Main rerun
  after the fork is not overwritten by the stamp the branch copied at fork.
- Other copy-on-write resources are few (they are promoted one by one), so
  their Main rows are locked and compared outright.

The cost is O(CoW) set-based plus a fingerprint per changed row.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, SQLModel, col, select

from backend.core.ontology.branch_fingerprint import (
    RUN_PROVENANCE_COLUMNS,
    main_matches_branch_point,
    scoped_object_snapshot,
)
from backend.core.ontology.branch_visibility import main_owned_clause, main_owned_sql
from backend.models.project_branches import ProjectBranch, ProjectBranchCommit
from backend.modules.project_branches.branch_conflicts import MAIN_DIVERGED, BranchConflict
from backend.modules.project_branches.branch_resource_integrity import NAMED_MODELS
from backend.modules.project_branches.commit_tree import commit_tree, tree_sql
from backend.modules.project_branches.merge_entries import MergeCommitEntry
from backend.modules.project_branches.merge_layered_plan import GRAPH_TABLES, uuid_array
from backend.modules.project_branches.merge_layered_timeseries import COPIES

ENTITY_REMAP = "_layered_merge_entity_remap"
BRANCH_POINTS = "_layered_merge_branch_points"
_CHUNK = 5_000


class FlipDiverged(ValueError):
    """Main changed under copy-on-write edits after readiness."""

    def __init__(self, conflicts: list[BranchConflict]) -> None:
        self.conflicts = conflicts
        super().__init__(
            f"Main changed under {len(conflicts)} edited resource(s) after the readiness "
            "check; the branch was handed back. Rebase the changes and merge again."
        )

    def as_report(self) -> dict[str, Any]:
        return {
            "status": "failed",
            "count": len(self.conflicts),
            "conflicts": [conflict.as_row() for conflict in self.conflicts],
        }


def flip_span(session: Session, readiness_xid: int | None) -> int | None:
    """How many transactions ago the readiness watermark is, from this one.

    ``age(xmin)`` counts from this transaction's id, so it is assigned here.
    ``None`` (no watermark recorded) re-checks every edited row.
    """

    current = int(session.execute(text("SELECT pg_current_xact_id()::text::bigint")).scalar_one())
    if readiness_xid is None:
        return None
    return max(min(current - int(readiness_xid), 2**31 - 1), 0)


def _set_list(table_name: str) -> str:
    table = SQLModel.metadata.tables[table_name]
    values = []
    for column in table.c:
        if column.name in {"id", "project_branch_id", "created_at", "updated_at"}:
            continue
        if column.name in {"from_entity_id", "to_entity_id"}:
            values.append(
                f"{column.name} = COALESCE((SELECT remap.logical_id FROM {ENTITY_REMAP} "
                f"remap WHERE remap.working_id = working.{column.name}), "
                f"working.{column.name})"
            )
        elif column.name in RUN_PROVENANCE_COLUMNS:
            # The branch copy still carries the stamp it was forked with: the
            # branch did not restamp it, so Main's current stamp stands.
            values.append(
                f"{column.name} = CASE WHEN COALESCE(to_jsonb(working.{column.name}), "
                f"'null'::jsonb) = point.base -> '{column.name}' "
                f"THEN main.{column.name} ELSE working.{column.name} END"
            )
        else:
            values.append(f"{column.name} = working.{column.name}")
    values.append("updated_at = now()")
    return ", ".join(values)


def _stage_branch_points(session: Session, commit: ProjectBranchCommit) -> None:
    """The run provenance each graph edit's Main row carried when it was forked.

    Read from the edits' recorded ``base_snapshot``; an edit recorded without
    one has no row here, and its working copy's stamps are applied as they are.
    """

    tree, params = tree_sql(
        commit,
        prefix="branch_point",
        per_change_only=True,
        where=text("resource_kind IN ('entity', 'relationship') AND change_type <> 'deleted'"),
    )
    session.execute(text(f"DROP TABLE IF EXISTS {BRANCH_POINTS}"))
    session.execute(
        text(
            f"CREATE TEMP TABLE {BRANCH_POINTS} ON COMMIT DROP AS "
            "SELECT entry.resource_kind AS kind, entry.resource_id AS working_id, "
            "(SELECT jsonb_object_agg(field.key, field.value) "
            "FROM jsonb_each(entry.details -> 'base_snapshot') AS field "
            "WHERE field.key = ANY(:provenance)) AS base "
            f"FROM {tree} AS entry "
            "WHERE entry.resource_id <> entry.logical_resource_id "
            "AND jsonb_typeof(entry.details -> 'base_snapshot') = 'object'"
        ),
        {**params, "provenance": sorted(RUN_PROVENANCE_COLUMNS)},
    )
    session.execute(text(f"CREATE UNIQUE INDEX ON {BRANCH_POINTS} (kind, working_id)"))
    session.execute(text(f"ANALYZE {BRANCH_POINTS}"))


def apply_graph_edits(
    session: Session,
    *,
    branch: ProjectBranch,
    commit: ProjectBranchCommit,
    counts: dict[str, int],
    span: int | None,
) -> None:
    """Copy each committed graph working copy into its logical Main row, set-based."""

    if any(counts.get(kind, 0) for kind in GRAPH_TABLES):
        _stage_branch_points(session, commit)
    for kind, table_name in GRAPH_TABLES.items():
        expected = counts.get(kind, 0)
        if not expected:
            continue
        update = (
            f"UPDATE {table_name} main SET {_set_list(table_name)} "
            f"FROM {COPIES} copy LEFT JOIN {BRANCH_POINTS} point "
            "ON point.kind = copy.kind AND point.working_id = copy.working_id, "
            f"{table_name} working "
            "WHERE copy.kind = :kind AND main.id = copy.logical_id "
            "AND working.id = copy.working_id "
            f"AND main.id = ANY(ARRAY(SELECT logical_id FROM {COPIES} WHERE kind = :kind)) "
            f"AND working.id = ANY(ARRAY(SELECT working_id FROM {COPIES} WHERE kind = :kind)) "
            f"AND {main_owned_sql('main', table=table_name)} "
        )
        applied: set[uuid.UUID] = set()
        if span is not None:
            applied = set(
                session.scalars(
                    text(update + "AND age(main.xmin) > :span RETURNING main.id"),
                    {"kind": kind, "span": span},
                )
            )
        pending = [
            (working_id, logical_id)
            for working_id, logical_id in session.execute(
                text(f"SELECT working_id, logical_id FROM {COPIES} WHERE kind = :kind"),
                {"kind": kind},
            )
            if logical_id not in applied
        ]
        for start in range(0, len(pending), _CHUNK):
            chunk = pending[start : start + _CHUNK]
            _raise_on_divergence(session, branch, commit, kind, chunk)
            applied.update(
                session.scalars(
                    text(update + "AND main.id = ANY(:ids) RETURNING main.id").bindparams(
                        uuid_array("ids")
                    ),
                    {"kind": kind, "ids": [logical_id for _working, logical_id in chunk]},
                )
            )
        if len(applied) != expected:
            raise ValueError(
                f"copy-on-write {kind} edits lost their working or Main rows "
                f"({len(applied)} of {expected} applied)"
            )


def recheck_other_edits(
    session: Session,
    branch: ProjectBranch,
    commit: ProjectBranchCommit,
    edits: list[MergeCommitEntry],
) -> None:
    """Lock and compare the Main rows of non-graph copy-on-write edits."""

    by_kind: dict[str, list[tuple[uuid.UUID, uuid.UUID]]] = {}
    for change in edits:
        if change.resource_kind in GRAPH_TABLES or change.resource_kind not in NAMED_MODELS:
            continue
        by_kind.setdefault(change.resource_kind, []).append(
            (change.resource_id, change.logical_resource_id)
        )
    for kind, pairs in sorted(by_kind.items()):
        for start in range(0, len(pairs), _CHUNK):
            _raise_on_divergence(session, branch, commit, kind, pairs[start : start + _CHUNK])


def _raise_on_divergence(
    session: Session,
    branch: ProjectBranch,
    commit: ProjectBranchCommit,
    kind: str,
    pairs: list[tuple[uuid.UUID, uuid.UUID]],
) -> None:
    """Lock the Main rows of ``pairs`` (working, logical) and compare their branch points."""

    if not pairs:
        return
    model: Any = NAMED_MODELS[kind][0]
    main_rows = {
        row.id: row
        for row in session.exec(
            select(model)
            .where(col(model.id).in_([logical for _working, logical in pairs]))
            .where(main_owned_clause(model))
            .with_for_update()
            .execution_options(populate_existing=True, include_all_project_branches=True)
        ).all()
    }
    entries = {
        entry.resource_id: entry
        for entry in commit_tree(session, commit, keys=[(kind, working) for working, _ in pairs])
    }
    conflicts = []
    for working, logical in pairs:
        entry = entries.get(working)
        main = main_rows.get(logical)
        details = (entry.details or {}) if entry is not None else {}
        if main is not None and main_matches_branch_point(scoped_object_snapshot(main), details):
            continue
        conflicts.append(
            BranchConflict(
                change_id=None,
                resource_kind=kind,
                resource_id=working,
                display_name=entry.display_name if entry is not None else str(working),
                reason=MAIN_DIVERGED,
                detail=(
                    "the Main resource this edit was branched from was deleted after the "
                    "readiness check; revert this change"
                    if main is None
                    else "Main changed after the readiness check; rebase replays the edit "
                    "onto Main's current state"
                ),
            )
        )
    if conflicts:
        raise FlipDiverged(conflicts)


__all__ = [
    "ENTITY_REMAP",
    "FlipDiverged",
    "apply_graph_edits",
    "flip_span",
    "recheck_other_edits",
]
