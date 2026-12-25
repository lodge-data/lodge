"""Undo the pre-flip batches of a layered merge (``merge_layered_batches``).

A cancelled or failed merge hands back its branch row for row: resources back
from the residual branch first, so that re-pointing their facts registers
nothing new, then the rebase, the ledger and every other evicted row. The
residual branch is deleted last, after the registry rows its evictions created.

A residual can hold millions of rows, so the restore runs in batches like the
batches it undoes. ``step`` is called after each batch with the updated state;
the worker saves the state and commits there, so a restore that stops resumes
from the step and cursor it reached. Every step is idempotent up to its
cursor: a label move matches only rows still on the residual branch, and the
rebase undo keeps its cursor and the rows it must leave in the state.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable

from sqlalchemy import text
from sqlmodel import Session

from backend.migrations.foreign_target_triggers import REGISTRY_TABLE
from backend.models.project_branches import ProjectBranchCommit, ProjectBranchMergeRun
from backend.modules.project_branches.merge_graph_revisions import restore_memberships
from backend.modules.project_branches.merge_input_writes import merge_input_actor, merge_input_write
from backend.modules.project_branches.merge_layered_ledger import move_ledger_in_key_order
from backend.modules.project_branches.merge_layered_plan import (
    BATCH_SIZE,
    GRAPH_TABLES,
    REBASED_FACTS,
    LayeredState,
    WorkingCopy,
    fact_columns,
    label_assignments,
    uuid_array,
    working_copy_batch,
)
from backend.modules.project_branches.merge_layered_progress import (
    StatementDone,
    rowcount,
    run_batches,
)

RestoreStep = Callable[[LayeredState], None]
"""Called after each restore batch; saves the state and commits."""

RESTORE_STEPS = (
    "graph_labels",
    "rebase",
    "ledger",
    "fact_labels",
    "graph_revisions",
    "residual_branch",
)


def restore_preflip(
    session: Session,
    *,
    branch_id: uuid.UUID,
    commit: ProjectBranchCommit | None,
    state: LayeredState,
    run: ProjectBranchMergeRun | None = None,
    step: RestoreStep | None = None,
    done: StatementDone | None = None,
) -> None:
    """Undo every pre-flip stage, leaving the branch exactly as before the merge.

    ``done`` is told each batch's stage (``restore.<step>.<table>``) and rows
    after the batch has committed.
    """

    def batch_done(stage: str, rows: int) -> None:
        if step is not None:
            step(state)
        if done is not None:
            done(f"restore.{stage}", rows)

    state.restoring = True
    residual = state.residual_branch_id
    facts = {column.table for column in fact_columns()} | {"asset_edges", "asset_unit_provenance"}
    for name in RESTORE_STEPS:
        if name in state.restore_done:
            continue
        if name == "graph_labels":
            # Working copies first: re-pointing their facts back at them then
            # finds them labelled with the branch, and registers nothing.
            for kind, table in GRAPH_TABLES.items():
                _restore_labels(session, table, branch_id, residual, batch_done, kind=kind, run=run)
        elif name == "rebase":
            if commit is not None and ("rebase" in state.done or state.rebase_after is not None):
                _undo_rebase(session, branch_id, commit, state, batch_done)
        elif name == "ledger":
            move_ledger_in_key_order(
                session,
                source=residual,
                target=branch_id,
                moved=lambda rows: batch_done("ledger", rows),
                run=run,
            )
        elif name == "fact_labels":
            for table in sorted(facts):
                _restore_labels(session, table, branch_id, residual, batch_done)
        elif name == "graph_revisions":
            restore_memberships(
                session,
                branch_id,
                state,
                lambda rows: batch_done("labels.entity_graph_revision_memberships", rows),
            )
        else:
            # The registry rows the evictions registered for the residual
            # branch go before it; nothing else references it before a flip.
            _batched(
                session,
                f"DELETE FROM {REGISTRY_TABLE} WHERE ctid IN (SELECT ctid FROM "
                f"{REGISTRY_TABLE} WHERE branch_id = :residual LIMIT :limit)",
                {"residual": residual},
                lambda rows: batch_done("registry", rows),
            )
            session.execute(
                text("DELETE FROM project_branches WHERE id = :residual"), {"residual": residual}
            )
        state.restore_done.append(name)
        if name != RESTORE_STEPS[-1]:
            batch_done(name, 0)
    state.rebase_after = None
    state.rebase_kept = {}
    state.restoring = False
    state.restored = True


def _batched(
    session: Session, sql: str, params: dict[str, object], done: Callable[[int], None]
) -> None:
    run_batches(session, sql, params, BATCH_SIZE, done)


def _restore_labels(
    session: Session,
    table: str,
    branch_id: uuid.UUID,
    residual_id: uuid.UUID,
    batch_done: StatementDone,
    *,
    kind: str | None = None,
    run: ProjectBranchMergeRun | None = None,
) -> None:
    params: dict[str, object] = {"branch": branch_id, "residual": residual_id}
    if kind is not None and merge_input_actor(run) is not None:
        select_ids = text(
            f"SELECT id FROM {table} WHERE project_branch_id = :residual LIMIT :limit FOR UPDATE"
        )
        update = text(
            f"UPDATE {table} SET {label_assignments(table, 'branch')} "
            "WHERE project_branch_id = :residual AND id = ANY(:ids)"
        ).bindparams(uuid_array("ids"))
        while ids := list(session.scalars(select_ids, {**params, "limit": BATCH_SIZE})):
            with merge_input_write(session, run, kind, ids):
                restored = rowcount(session.execute(update, {**params, "ids": ids}))
            if restored != len(ids):
                raise ValueError("branch graph changed during merge recovery")
            batch_done(f"labels.{table}", restored)
        return
    _batched(
        session,
        f"UPDATE {table} SET {label_assignments(table, 'branch')} WHERE ctid IN ("
        f"SELECT ctid FROM {table} WHERE project_branch_id = :residual LIMIT :limit)",
        params,
        lambda rows: batch_done(f"labels.{table}", rows),
    )


def _undo_rebase(
    session: Session,
    branch_id: uuid.UUID,
    commit: ProjectBranchCommit,
    state: LayeredState,
    batch_done: StatementDone,
) -> None:
    skipped = set(state.skipped)
    while copies := working_copy_batch(session, branch_id, commit, state.restore_after, skipped):
        committed: list[WorkingCopy] = [copy for copy in copies if copy.committed]
        restored = 0
        for fact in REBASED_FACTS:
            pairs = [copy for copy in committed if copy.kind == fact.kind]
            if not pairs:
                continue
            params = {
                "branch": branch_id,
                "working": [copy.working_id for copy in pairs],
                "logical": [copy.logical_id for copy in pairs],
                "kept": state.rebase_kept.get(fact.table, []),
                "table": fact.table,
                "kind": fact.kind,
            }
            rows = rowcount(
                session.execute(
                    text(
                        f"UPDATE {fact.table} AS fact SET {fact.column} = copy.working_id "
                        "FROM unnest(:working, :logical) AS copy(working_id, logical_id) "
                        f"WHERE fact.{fact.column} = copy.logical_id "
                        "AND fact.project_branch_id = :branch "
                        f"AND fact.{fact.branch_row_id} <> ALL(:kept)"
                    ).bindparams(uuid_array("working"), uuid_array("logical"), uuid_array("kept")),
                    params,
                )
            )
            # The rebase registered the logical rows as foreign targets; drop
            # the entries no branch fact points at any more.
            session.execute(
                text(
                    f"DELETE FROM {REGISTRY_TABLE} registry WHERE registry.branch_id = :branch "
                    "AND registry.table_name = :table AND registry.target_kind = :kind "
                    "AND registry.target_id = ANY(:logical) AND NOT EXISTS (SELECT 1 "
                    f"FROM {fact.table} fact WHERE fact.{fact.column} = registry.target_id "
                    "AND fact.project_branch_id = :branch)"
                ).bindparams(uuid_array("logical")),
                params,
            )
            restored += rows
        state.restore_after = (copies[-1].kind, copies[-1].working_id)
        batch_done("rebase", restored)
    state.restore_after = None


__all__ = ["RESTORE_STEPS", "RestoreStep", "restore_preflip"]
