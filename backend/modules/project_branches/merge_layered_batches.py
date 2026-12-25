"""Pre-flip batches of a layered merge, and undoing them.

Before the flip nothing a batch writes is Main-visible: the branch is not yet a
member, and every write moves or re-points rows that carry the branch's label.
Each batch commits, so a long merge holds no locks across batches, and each is
idempotent, so a resumed run repeats at most the batch it was in. The stages,
in order:

1. ``evict_registry``: evidence the branch wrote on Main rows it did not copy
   that Main already holds moves to the residual branch; every other such fact
   stays and is promoted (``merge_layered_foreign.evict_duplicate_evidence``).
   Found through the foreign-target registry.
2. ``evict_residual``: every resource that must not become Main (unsettled,
   excluded and skipped changes, and every copy-on-write working copy) moves to
   the residual branch with its facts and lineage, found through the target
   indexes. Facts a committed working copy passes to its Main row stay.
3. ``move_ledger``: the unsettled and skipped ledger rows follow, so the member
   ledger describes exactly what merged.
4. ``evict_foreign_lineage``: lineage the branch recorded on resources the
   merge does not bring (untouched Main resources) stays behind, as today.
5. ``rebase``: facts of committed working copies are re-pointed at the logical
   Main row, keeping the branch label (``merge_layered_plan.REBASED_FACTS``).
6. ``promote_graph_revisions``: the memberships of the branch's resolution
   chain are relabelled to Main (``merge_graph_revisions``). They belong to
   revisions no Main pointer names until the flip, so Main reads nothing new.

``merge_layered_restore.restore_preflip`` undoes them exactly: a cancelled or
failed merge hands back the branch as it was.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Callable

from sqlalchemy import text
from sqlmodel import Session

from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchCommit,
    ProjectBranchMergeRun,
)
from backend.modules.project_branches.merge_input_writes import merge_input_write
from backend.modules.project_branches.merge_layered_ledger import move_ledger_in_key_order
from backend.modules.project_branches.merge_layered_plan import (
    BATCH_SIZE,
    GRAPH_TABLES,
    REBASED_COLUMNS,
    REBASED_FACTS,
    LayeredState,
    fact_columns,
    key_match,
    label_assignments,
    leads_an_index,
    probed_ctids,
    unsettled_batch,
    uuid_array,
    working_copy_batch,
)
from backend.modules.project_branches.merge_layered_progress import rowcount

Step = Callable[[str, int], None]
"""Called after each batch with the stage name and the rows it wrote; commits."""


def evict_residual(
    session: Session,
    branch: ProjectBranch,
    commit: ProjectBranchCommit,
    state: LayeredState,
    step: Step,
    *,
    run: ProjectBranchMergeRun | None = None,
) -> int:
    """Stage 2: move every resource that must not become Main, with its facts."""

    moved = 0
    after: tuple[str, uuid.UUID] | None = None
    while batch := unsettled_batch(session, branch.id, after):
        by_kind: dict[str, list[uuid.UUID]] = defaultdict(list)
        for kind, row_id in batch:
            by_kind[kind].append(row_id)
        for kind, ids in by_kind.items():
            moved += _evict(session, branch.id, state.residual_branch_id, kind, ids, set(), run)
        step("evict_residual", len(batch))
        after = batch[-1]
    skipped: dict[str, list[uuid.UUID]] = defaultdict(list)
    for kind, row_id in state.skipped:
        skipped[kind].append(row_id)
    for kind, ids in skipped.items():
        moved += _evict(session, branch.id, state.residual_branch_id, kind, ids, set(), run)
    step("evict_residual", len(state.skipped))
    cursor: tuple[str, uuid.UUID] | None = None
    skip_set = set(state.skipped)
    while copies := working_copy_batch(session, branch.id, commit, cursor, skip_set):
        for kind in GRAPH_TABLES:
            of_kind = [copy for copy in copies if copy.kind == kind]
            if of_kind:
                moved += _evict(
                    session,
                    branch.id,
                    state.residual_branch_id,
                    kind,
                    [copy.working_id for copy in of_kind],
                    {copy.working_id for copy in of_kind if copy.committed},
                    run,
                )
        step("evict_residual", len(copies))
        cursor = (copies[-1].kind, copies[-1].working_id)
    return moved


def _evict(
    session: Session,
    branch_id: uuid.UUID,
    residual_id: uuid.UUID,
    kind: str,
    ids: list[uuid.UUID],
    committed: set[uuid.UUID],
    run: ProjectBranchMergeRun | None,
) -> int:
    """Move resources ``ids`` of ``kind`` and what follows them to the residual branch.

    ``committed`` are committed working copies: their rebased facts and their
    lineage (re-pointed at the Main row in the flip) stay with the branch.
    """

    params = {"branch": branch_id, "residual": residual_id, "kind": kind}
    moved = 0
    uncommitted = [row_id for row_id in ids if row_id not in committed]
    table = GRAPH_TABLES.get(kind)
    if table is not None:
        with merge_input_write(session, run, kind, ids):
            moved += _move(session, table, "id", ids, params)
        for column in fact_columns():
            if column.kind != kind:
                continue
            targets = uncommitted if (column.table, column.column) in REBASED_COLUMNS else ids
            moved += _move(session, column.table, column.column, targets, params)
    if uncommitted:
        moved += rowcount(
            session.execute(
                text(
                    f"UPDATE asset_edges SET {label_assignments('asset_edges', 'residual')} "
                    "WHERE project_branch_id = :branch AND ("
                    "(upstream_kind = :kind AND upstream_id = ANY(:ids)) OR "
                    "(downstream_kind = :kind AND downstream_id = ANY(:ids)))"
                ).bindparams(uuid_array("ids")),
                {**params, "ids": uncommitted},
            )
        )
        moved += rowcount(
            session.execute(
                text(
                    "UPDATE asset_unit_provenance SET "
                    f"{label_assignments('asset_unit_provenance', 'residual')} "
                    "WHERE project_branch_id = :branch AND asset_kind = :kind "
                    "AND asset_id = ANY(:ids)"
                ).bindparams(uuid_array("ids")),
                {**params, "ids": uncommitted},
            )
        )
    return moved


def _move(
    session: Session, table: str, column: str, ids: list[uuid.UUID], params: dict[str, object]
) -> int:
    """Move the branch rows of ``table`` whose ``column`` is in ``ids`` to the residual branch.

    Through one index probe per id where an index leads with ``column``
    (``probed_ctids``); otherwise one pass over the branch's rows.
    """

    if not ids:
        return 0
    rows = (
        f"ctid = ANY({probed_ctids(table, column, 'ids')})"
        if leads_an_index(table, column)
        else f"{column} = ANY(:ids)"
    )
    return rowcount(
        session.execute(
            text(
                f"UPDATE {table} SET {label_assignments(table, 'residual')} "
                f"WHERE {rows} AND project_branch_id = :branch"
            ).bindparams(uuid_array("ids")),
            {**params, "ids": ids},
        )
    )


def move_unmerged_ledger(
    session: Session,
    branch: ProjectBranch,
    state: LayeredState,
    step: Step,
    *,
    run: ProjectBranchMergeRun | None = None,
) -> int:
    """Stage 3: the member's ledger keeps only what merged."""

    moved = move_ledger_in_key_order(
        session,
        source=branch.id,
        target=state.residual_branch_id,
        moved=lambda count: step("move_ledger", count),
        unsettled_only=True,
        run=run,
    )
    for kind, row_id in state.skipped:
        with merge_input_write(session, run, kind, [row_id]):
            moved += rowcount(
                session.execute(
                    text(
                        "UPDATE project_branch_changes SET branch_id = :residual "
                        "WHERE branch_id = :branch AND resource_kind = :kind AND resource_id = :id"
                    ),
                    {
                        "branch": branch.id,
                        "residual": state.residual_branch_id,
                        "kind": kind,
                        "id": row_id,
                    },
                ),
            )
    step("move_ledger", len(state.skipped))
    return moved


def _accepted(kind: str, asset_id: str) -> str:
    """SQL: the asset is one the merge keeps (created and accepted, or a settled change)."""

    graph = " OR ".join(
        f"({kind} = '{name}' AND EXISTS (SELECT 1 FROM {table} kept "
        f"WHERE kept.id = {asset_id} AND kept.project_branch_id = :branch))"
        for name, table in GRAPH_TABLES.items()
    )
    return (
        f"({graph} OR EXISTS (SELECT 1 FROM project_branch_changes change "
        f"WHERE change.branch_id = :branch AND change.resource_kind = {kind} "
        f"AND change.logical_resource_id = {asset_id} AND change.change_type <> 'deleted') "
        "OR EXISTS (SELECT 1 FROM project_branch_changes change "
        f"WHERE change.resource_id = {asset_id} AND change.branch_id = :branch "
        f"AND change.resource_kind = {kind} AND change.change_type <> 'deleted'))"
    )


def evict_foreign_lineage(
    session: Session, branch: ProjectBranch, state: LayeredState, step: Step
) -> int:
    """Stage: lineage written on resources this merge does not bring to Main.

    Today's merge promotes an edge only into a resource it promotes, and a
    current provenance unit only of one; the rest (lineage the branch recorded
    on untouched Main resources) stays behind. Runs after the ledger move, so
    every change left on the branch is one that merges. Walks the branch's
    edges and units in their ``(tenant, branch, ...)`` index order, one page
    per batch.
    """

    moved = 0
    tenant = "tenant_id IS NULL" if branch.tenant_id is None else "tenant_id = :tenant"
    for table, columns in (
        ("asset_edges", ("downstream_kind", "downstream_id")),
        ("asset_unit_provenance", ("asset_kind", "asset_id")),
    ):
        kind, asset = columns
        after: tuple[str, uuid.UUID] | None = None
        while True:
            cursor = f"AND ({kind}, {asset}) > (:after_kind, :after_id)" if after else ""
            page = session.execute(
                text(
                    f"SELECT {kind}, {asset} FROM {table} WHERE {tenant} "
                    f"AND project_branch_id = :branch {cursor} "
                    f"ORDER BY {kind}, {asset} LIMIT :limit"
                ),
                {
                    "tenant": branch.tenant_id,
                    "branch": branch.id,
                    "after_kind": after[0] if after else None,
                    "after_id": after[1] if after else None,
                    "limit": BATCH_SIZE,
                },
            ).all()
            if not page:
                break
            low, high = page[0], page[-1]
            result = session.execute(
                text(
                    f"UPDATE {table} row SET {label_assignments(table, 'residual')} "
                    f"WHERE row.{tenant} AND row.project_branch_id = :branch "
                    f"AND (row.{kind}, row.{asset}) >= (:low_kind, :low_id) "
                    f"AND (row.{kind}, row.{asset}) <= (:high_kind, :high_id) "
                    f"AND NOT {_accepted(f'row.{kind}', f'row.{asset}')}"
                ),
                {
                    "tenant": branch.tenant_id,
                    "branch": branch.id,
                    "residual": state.residual_branch_id,
                    "low_kind": low[0],
                    "low_id": low[1],
                    "high_kind": high[0],
                    "high_id": high[1],
                },
            )
            moved += rowcount(result)
            step("evict_foreign_lineage", rowcount(result))
            after = (high[0], high[1])
    return moved


def rebase_working_copy_facts(
    session: Session,
    branch: ProjectBranch,
    commit: ProjectBranchCommit,
    state: LayeredState,
    step: Step,
) -> int:
    """Stage 4: facts of committed working copies move to the logical Main row.

    A branch row already on the logical row (a fact written on the Main row
    before the copy) that has the same key as a working-copy fact is evicted,
    since the working copy's fact replaces it; the others are recorded so that
    undoing the rebase leaves them where they were. The cursor and that record
    commit with each batch.
    """

    rebased = 0
    skipped = set(state.skipped)
    while copies := working_copy_batch(session, branch.id, commit, state.rebase_after, skipped):
        committed = [copy for copy in copies if copy.committed]
        for fact in REBASED_FACTS:
            pairs = [copy for copy in committed if copy.kind == fact.kind]
            if not pairs:
                continue
            params = {
                "branch": branch.id,
                "residual": state.residual_branch_id,
                "working": [copy.working_id for copy in pairs],
                "logical": [copy.logical_id for copy in pairs],
            }
            if fact.twin is not None and fact.match_target:
                keys = (
                    f" AND {key_match('prior', 'fact', fact.table, fact.twin)}" if fact.twin else ""
                )
                session.execute(
                    text(
                        f"UPDATE {fact.table} AS prior SET "
                        f"{label_assignments(fact.table, 'residual')} "
                        "FROM unnest(:working, :logical) AS copy(working_id, logical_id), "
                        f"{fact.table} AS fact "
                        f"WHERE prior.{fact.column} = copy.logical_id "
                        "AND prior.project_branch_id = :branch "
                        f"AND fact.{fact.column} = copy.working_id "
                        f"AND fact.project_branch_id = :branch{keys}"
                    ).bindparams(uuid_array("working"), uuid_array("logical")),
                    params,
                )
            kept = list(
                session.scalars(
                    text(
                        f"SELECT {fact.branch_row_id} FROM {fact.table} "
                        f"WHERE {fact.column} = ANY(:logical) AND project_branch_id = :branch"
                    ).bindparams(uuid_array("logical")),
                    params,
                )
            )
            if kept:
                state.rebase_kept.setdefault(fact.table, []).extend(kept)
            result = session.execute(
                text(
                    f"UPDATE {fact.table} AS fact SET {fact.column} = copy.logical_id "
                    "FROM unnest(:working, :logical) AS copy(working_id, logical_id) "
                    f"WHERE fact.{fact.column} = copy.working_id "
                    "AND fact.project_branch_id = :branch"
                ).bindparams(uuid_array("working"), uuid_array("logical")),
                params,
            )
            rebased += rowcount(result)
        state.rebase_after = (copies[-1].kind, copies[-1].working_id)
        step("rebase", len(copies))
    return rebased


__all__ = [
    "evict_foreign_lineage",
    "evict_residual",
    "move_unmerged_ledger",
    "rebase_working_copy_facts",
]
