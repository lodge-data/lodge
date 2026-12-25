"""What a merge left out, kept where nothing purges it and recoverable as a branch.

A layered merge promotes the commit and moves the uncommitted ledger and graph
rows to the merge's residual branch. The per-change tables
(``RELABEL_AT_MERGE_TABLES``: mappings, tables, workspaces, files and their
children) promote only committed resources, so an uncommitted one stays
labelled with the merged branch, beside history that annotation promotion still
carries to Main. Before the member's compaction purge deletes what is left,
``park_member_leftovers`` moves those rows to the residual branch, once the
history is promoted (``compaction_member.finish_member``).

``recover_merge_leftovers`` turns the residual into an ordinary active branch:
the user reviews it, commits and merges it like any other. Rows keep their ids,
ledger and history. It first brings over the per-change rows of the resources
its ledger names, with the rows that reference them, and sets aside graph rows
the merge discarded (working copies whose committed edit reached Main,
duplicates of Main facts), which no ledger change describes, with their facts.
Recovered rows that named a committed working copy are re-pointed at its Main
row, as the flip does for the rows it keeps.

A change whose rows no longer exist anywhere cannot be recovered: something
removed them before the merge without updating the ledger. Its ledger row goes
to the same hidden branch as the discards, so the recovered branch lists only
work it holds, and the recovery reports how many changes it could not bring
back. Nothing is deleted.

Recovery moves every row of the leftovers in one transaction. On a large merge
that outlasts a request, so it runs as a ``recover_leftovers`` branch run
(``branch_runs.enqueue_branch_run``) and reports progress after every
statement.
"""

from __future__ import annotations

import logging
import uuid
from functools import cache

from sqlalchemy import text
from sqlmodel import Session, SQLModel, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.project_branches.merge_classes import LAYERED_TABLES, RELABEL_AT_MERGE_TABLES
from backend.models.project_branches import ProjectBranch
from backend.models.project_main_members import ProjectMainMember
from backend.modules.events import emit_domain_event
from backend.modules.project_branches.merge_annotations import asset_table
from backend.modules.project_branches.merge_layered_plan import (
    BATCH_SIZE,
    label_assignments,
    uuid_array,
)
from backend.modules.project_branches.merge_layered_progress import (
    StatementDone,
    ignore,
    rowcount,
    run_batches,
)
from backend.modules.project_branches.merge_layered_references import (
    create_remap,
    remap_table,
    remap_to_main_rows,
)
from backend.modules.project_branches.merge_layered_timeseries import COPIES
from backend.modules.project_branches.merge_leftover_types import (
    LeftoverRecovery,
    MergeLeftovers,
    available_recovery_name,
    residual_for_member,
)
from backend.modules.project_branches.merge_membership import (
    RESIDUAL_PURPOSE,
    create_residual_branch,
)
from backend.modules.project_branches.stage_state import uncommitted_changes

logger = logging.getLogger(__name__)

_GRAPH_KINDS = {"entities": "entity", "entity_relationships": "relationship"}

#: How many unrecoverable changes a recovery names.
_EXAMPLE_LIMIT = 5


@cache
def _children_first() -> tuple[str, ...]:
    """Every per-change table, each referencing table before the tables it references."""

    ordered = [
        table.name
        for table in reversed(SQLModel.metadata.sorted_tables)
        if table.name in RELABEL_AT_MERGE_TABLES
    ]
    return (*ordered, *(table for table in RELABEL_AT_MERGE_TABLES if table not in ordered))


#: Discarded graph rows of the residual being recovered.
_DISCARDS = "_merge_leftover_discards"


#: Ids of the leftover resources being recovered and the rows moved with them.
_LEFTOVER_IDS = "_merge_leftover_ids"


@cache
def _matching_columns() -> dict[str, tuple[str, ...]]:
    """Per-change table -> its own ``id`` (when it has one) and its columns that
    reference another per-change table: what ties a row to a leftover resource."""

    tables = {table.name: table for table in SQLModel.metadata.sorted_tables}
    return {
        name: tuple(
            sorted(
                ({"id"} if "id" in tables[name].c else set())
                | {
                    key.parent.name
                    for key in tables[name].foreign_keys
                    if key.column.table.name in RELABEL_AT_MERGE_TABLES
                }
            )
        )
        for name in RELABEL_AT_MERGE_TABLES
        if name in tables
    }


def park_member_leftovers(
    session: Session, member_id: uuid.UUID, residual_id: uuid.UUID
) -> dict[str, int]:
    """Move the merged branch's unpromoted per-change rows to its residual branch.

    Every committed per-change resource is relabelled to Main by the flip, so
    a row still carrying the member's label is one the merge did not take.
    Children move before their parents, so a row's guard (a pipeline trigger
    checks its pipeline) still finds the parent where the row was.
    """

    moved = {
        table: run_batches(
            session,
            f"UPDATE {table} SET project_branch_id = :residual WHERE ctid IN ("
            f"SELECT ctid FROM {table} WHERE project_branch_id = :member LIMIT :limit)",
            {"member": member_id, "residual": residual_id},
            BATCH_SIZE,
        )
        for table in _children_first()
    }
    return {table: rows for table, rows in moved.items() if rows}


def bring_leftover_resources(
    session: Session,
    member_id: uuid.UUID,
    residual_id: uuid.UUID,
    done: StatementDone = ignore,
) -> dict[str, int]:
    """Move the per-change rows of the residual's ledger resources off the member.

    A resource the ledger names moves, then (parents first) every row that
    references one already moved: a mapping's runs, a table's versions. Other
    member rows, such as history annotation promotion still carries to Main,
    stay where they are.
    """

    session.execute(text(f"DROP TABLE IF EXISTS {_LEFTOVER_IDS}"))
    session.execute(
        text(
            f"CREATE TEMP TABLE {_LEFTOVER_IDS} ON COMMIT DROP AS "
            "SELECT DISTINCT resource_id AS id FROM project_branch_changes "
            "WHERE branch_id = :residual"
        ),
        {"residual": residual_id},
    )
    session.execute(text(f"CREATE UNIQUE INDEX ON {_LEFTOVER_IDS} (id)"))
    session.execute(text(f"ANALYZE {_LEFTOVER_IDS}"))
    columns = _matching_columns()
    moved: dict[str, int] = {}
    for table in reversed(_children_first()):
        matching = columns.get(table, ())
        if not matching:
            continue
        match = " OR ".join(
            f"row.{column} IN (SELECT id FROM {_LEFTOVER_IDS})" for column in matching
        )
        has_id = "id" in matching
        result = session.execute(
            text(
                f"UPDATE {table} row SET project_branch_id = :residual "
                f"WHERE row.project_branch_id = :member AND ({match})"
                + (" RETURNING row.id" if has_id else "")
            ),
            {"member": member_id, "residual": residual_id},
        )
        if not has_id:
            rows = rowcount(result)
        else:
            ids = list(result.scalars().all())
            rows = len(ids)
            if ids:
                # The rows that reference these move with them.
                session.execute(
                    text(
                        f"INSERT INTO {_LEFTOVER_IDS} SELECT unnest(CAST(:ids AS uuid[])) "
                        "ON CONFLICT DO NOTHING"
                    ),
                    {"ids": ids},
                )
        done(f"bring.{table}", rows)
        if rows:
            moved[table] = rows
    return moved


def member_leftover_tables(session: Session, member_id: uuid.UUID) -> list[str]:
    """The per-change tables that still hold a row labelled with the merged branch."""

    return [
        table
        for table in _children_first()
        if session.execute(
            text(f"SELECT EXISTS (SELECT 1 FROM {table} WHERE project_branch_id = :member)"),
            {"member": member_id},
        ).scalar_one()
    ]


def merge_leftovers(session: Session, branch: ProjectBranch) -> MergeLeftovers | None:
    """The leftovers of ``branch``'s merge, or None when it never joined Main."""

    member = session.exec(
        select(ProjectMainMember).where(ProjectMainMember.branch_id == branch.id)
    ).first()
    residual = residual_for_member(session, member)
    if residual is None:
        return None
    count, examples = uncommitted_changes(session, residual.id)
    return MergeLeftovers(
        residual_branch_id=residual.id,
        changes=count,
        examples=examples,
        recovered_branch_id=None if residual.purpose == RESIDUAL_PURPOSE else residual.id,
    )


def recoverable_residual(
    session: Session, branch: ProjectBranch, *, lock: bool = False
) -> ProjectBranch:
    """The hidden residual holding ``branch``'s merge leftovers, or why there is none.

    Read from Main's scope whatever the caller's: the residual's ledger is not
    the caller's branch.
    """

    with selected_branch_scope(None):
        query = select(ProjectMainMember).where(ProjectMainMember.branch_id == branch.id)
        member = session.exec(query.with_for_update() if lock else query).first()
        # ``merged_at`` is written with the flip: the merge landed in Main.
        if branch.merged_at is None or member is None:
            raise ValueError("only a merged branch has leftovers to recover")
        residual = residual_for_member(session, member, lock=lock)
        if residual is None:
            raise ValueError("the merge's leftover changes no longer exist")
        if residual.purpose != RESIDUAL_PURPOSE:
            raise ValueError(f"the leftover changes were already recovered as {residual.name!r}")
        if not uncommitted_changes(session, residual.id, example_limit=0)[0]:
            raise ValueError("this merge left no uncommitted changes behind")
    return residual


def recover_merge_leftovers(
    session: Session,
    *,
    branch: ProjectBranch,
    actor_id: uuid.UUID | None,
    done: StatementDone = ignore,
) -> LeftoverRecovery:
    """Reopen what ``branch``'s merge left out as an active branch to commit and merge.

    ``done`` is called after every statement with its stage and the rows it
    wrote. Everything happens in the caller's transaction.
    """

    with selected_branch_scope(None):
        residual = recoverable_residual(session, branch, lock=True)
        bring_leftover_resources(session, branch.id, residual.id, done)
        aside = _SetAside(session, branch=branch, residual=residual)
        unrecoverable, examples = _set_unrecoverable_aside(session, residual.id, aside, done)
        if unrecoverable:
            # The rows went before the merge without the ledger hearing of it:
            # whatever removed them is a bug, so say so where it is seen.
            logger.warning(
                "merge leftovers of branch %s: %d change(s) name rows that no longer "
                "exist and were set aside, e.g. %s",
                branch.id,
                unrecoverable,
                examples,
            )
        count, _ = uncommitted_changes(session, residual.id, example_limit=0)
        if not count:
            # Every leftover change had lost its rows: nothing to reopen, and
            # the residual stays hidden, now empty.
            return LeftoverRecovery(None, 0, unrecoverable, examples)
        _repoint_committed_copies(session, member_id=branch.id, residual_id=residual.id, done=done)
        _set_discards_aside(session, residual=residual, aside=aside, done=done)
        residual.name = available_recovery_name(session, residual, f"{branch.name} (recovered)")
        residual.description = (
            f"{count:,} change(s) the merge of {branch.name} left out of Main, "
            "recovered to commit and merge."
        )
        residual.status = "active"
        residual.purpose = "user"
        residual.archived_at = None
        session.add(residual)
        session.flush()
        emit_domain_event(
            session,
            "project.branch.restored",
            actor_id=actor_id,
            project_id=residual.project_id,
            tenant_id=residual.tenant_id,
            payload={
                "branch_id": str(residual.id),
                "branch_name": residual.name,
                "recovered_from_branch_id": str(branch.id),
                "uncommitted_changes": count,
                "unrecoverable_changes": unrecoverable,
            },
        )
    return LeftoverRecovery(residual, count, unrecoverable, examples)


class _SetAside:
    """The hidden branch a recovery sets rows aside on, created on first use."""

    def __init__(self, session: Session, *, branch: ProjectBranch, residual: ProjectBranch):
        self._session = session
        self._branch = branch
        self._residual = residual
        self._id: uuid.UUID | None = None

    def branch_id(self) -> uuid.UUID:
        if self._id is None:
            self._id = create_residual_branch(
                self._session,
                branch=self._branch,
                name=f"{self._branch.name} (merge discards {self._residual.id})",
                description=(
                    f"Set aside when the leftovers of {self._branch.name}'s merge were "
                    "recovered: rows the merge discarded (working copies whose committed "
                    "edit reached Main, duplicates of Main facts) and changes whose rows "
                    "no longer existed."
                ),
                created_by=self._residual.created_by,
            ).id
        return self._id


def _set_unrecoverable_aside(
    session: Session, residual_id: uuid.UUID, aside: _SetAside, done: StatementDone
) -> tuple[int, list[str]]:
    """Set aside the ledger rows of changes whose rows no longer exist anywhere.

    Raw SQL reads every branch, so a row on any branch (or in Main) counts as
    existing. A deletion has no row by design and is never set aside, and a
    kind with no checkable table is kept.
    """

    kinds = session.execute(
        text(
            "SELECT DISTINCT resource_kind FROM project_branch_changes "
            "WHERE branch_id = :residual AND change_type <> 'deleted'"
        ),
        {"residual": residual_id},
    ).scalars()
    total, examples = 0, list[str]()
    for kind in sorted(kinds):
        table = asset_table(kind)
        if table is None or "id" not in SQLModel.metadata.tables[table].c:
            continue
        missing = list(
            session.execute(
                text(
                    "SELECT change.id FROM project_branch_changes change "
                    "WHERE change.branch_id = :residual AND change.resource_kind = :kind "
                    "AND change.change_type <> 'deleted' AND NOT EXISTS ("
                    f"SELECT 1 FROM {table} row WHERE row.id = change.resource_id)"
                ),
                {"residual": residual_id, "kind": kind},
            ).scalars()
        )
        done(f"unrecoverable.{kind}", 0)
        if not missing:
            continue
        names = session.execute(
            text(
                "UPDATE project_branch_changes SET branch_id = :aside "
                "WHERE id = ANY(:ids) RETURNING display_name"
            ).bindparams(uuid_array("ids")),
            {"aside": aside.branch_id(), "ids": missing},
        ).scalars()
        examples += list(names)[: max(0, _EXAMPLE_LIMIT - len(examples))]
        total += len(missing)
        done(f"unrecoverable.{kind}.set_aside", len(missing))
    return total, examples


def _repoint_committed_copies(
    session: Session,
    *,
    member_id: uuid.UUID,
    residual_id: uuid.UUID,
    done: StatementDone,
) -> None:
    """Recovered rows name the Main row of each working copy the merge committed.

    The maps come from the member's ledger alone, which after the merge holds
    only committed changes; a recovered (uncommitted) working copy keeps the
    references to it, and its own merge re-points them.
    """

    for kind in ("entity", "relationship"):
        create_remap(session, kind, [member_id])
        done(f"remap.{kind}", 0)
    session.execute(text(f"DROP TABLE IF EXISTS {COPIES}"))
    session.execute(
        text(
            f"CREATE TEMP TABLE {COPIES} ON COMMIT DROP AS "
            f"SELECT 'entity'::text AS kind, working_id, logical_id FROM {remap_table('entity')} "
            "UNION ALL SELECT 'relationship'::text, working_id, logical_id "
            f"FROM {remap_table('relationship')}"
        )
    )
    session.execute(text(f"CREATE UNIQUE INDEX ON {COPIES} (kind, working_id)"))
    session.execute(text(f"ANALYZE {COPIES}"))
    remap_to_main_rows(session, residual_id, done)


def _set_discards_aside(
    session: Session, *, residual: ProjectBranch, aside: _SetAside, done: StatementDone
) -> None:
    """Move graph rows no ledger change describes, and their facts, to the set-aside branch."""

    session.execute(text(f"DROP TABLE IF EXISTS {_DISCARDS}"))
    session.execute(text(f"CREATE TEMP TABLE {_DISCARDS} (id uuid PRIMARY KEY) ON COMMIT DROP"))
    for table, kind in _GRAPH_KINDS.items():
        found = session.execute(
            text(
                f"INSERT INTO {_DISCARDS} SELECT row.id FROM {table} row "
                "WHERE row.project_branch_id = :residual AND NOT EXISTS ("
                "SELECT 1 FROM project_branch_changes change WHERE change.branch_id = :residual "
                "AND change.resource_kind = :kind AND change.resource_id = row.id)"
            ),
            {"residual": residual.id, "kind": kind},
        )
        done(f"discards.find.{table}", rowcount(found))
    if not session.execute(text(f"SELECT EXISTS (SELECT 1 FROM {_DISCARDS})")).scalar_one():
        return
    session.execute(text(f"ANALYZE {_DISCARDS}"))
    params = {"residual": residual.id, "discards": aside.branch_id()}
    for table, spec in LAYERED_TABLES.items():
        columns = (
            {column for column, target in spec.target_fks.items() if target in _GRAPH_KINDS}
            | {column for column in spec.promotion_targets if column != "id"}
            | ({"id"} if table in _GRAPH_KINDS else set())
        )
        # One statement per column, driven from the few discarded ids through
        # the column's index, rather than an OR that scans the whole residual.
        for column in sorted(columns):
            moved = session.execute(
                text(
                    f"UPDATE {table} row SET {label_assignments(table, 'discards')} "
                    f"FROM {_DISCARDS} discarded WHERE row.{column} = discarded.id "
                    "AND row.project_branch_id = :residual"
                ),
                params,
            )
            done(f"discards.{table}.{column}", rowcount(moved))


__all__ = [
    "LeftoverRecovery",
    "MergeLeftovers",
    "bring_leftover_resources",
    "member_leftover_tables",
    "merge_leftovers",
    "park_member_leftovers",
    "recover_merge_leftovers",
    "recoverable_residual",
]
