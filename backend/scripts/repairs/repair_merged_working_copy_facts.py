"""Return the facts a merge stranded with its working copies to Main (dry run by default).

Why: a layered merge evicts every copy-on-write working copy to the residual
branch and applies its edit to the logical Main row. Before every fact column was
in ``merge_layered_plan.REBASED_FACTS``, the facts of a committed copy in the
missing columns (tabular contributions, time-series refs and observations,
relationship contributions and assertions) were evicted with the copy instead.
Such a merge stranded the tabular contributions of every copied record that way:
Main's records lost the rows that resolve their source id, and every later run of
a mapping targeting them dropped those relationships.

Scope: one merged branch (a ``project_main_members`` row in state ``member``)
and its residual branch. Refused while a merge of the project or a compaction
of the member is active.

What ``--apply`` writes, per fact column and per batch of the member's
committed working copies (the member's ledger holds exactly those):

- each residual row on a copy is re-pointed at the copy's logical Main row and
  labelled Main, as the merge now does;
- where Main already holds a row with the fact's replacement key (``twin``),
  the merge's rule applies with the history repair's retroactive exception: a
  Main row written after the member joined Main is newer and keeps its key (the
  stranded row stays in the residual branch, logged ``main_kept``); an older
  one is replaced (its full row logged ``replaced_main_row``, then deleted).

Every batch prints one JSON line; ``--log-file`` also gets every moved row
(``moved``: table, row id, working copy, logical row). A dry run executes each
batch and rolls it back. A re-run is a no-op.

Usage:
    python -m backend.scripts.repairs.repair_merged_working_copy_facts \\
        --branch-id <merged branch uuid> [--batch-size 2000] [--apply] \\
        [--log-file repair.jsonl]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from datetime import datetime
from typing import Any, TextIO

from sqlalchemy import text
from sqlmodel import Session, SQLModel

from backend.core.ontology.branch_visibility import main_owned_sql
from backend.models.project_branch_changes import WORKING_COPY_SQL
from backend.models.registry import register_models
from backend.modules.project_branches.merge_layered_plan import (
    REBASED_FACTS,
    RebasedFact,
    key_match,
    main_label_assignments,
    uuid_array,
)
from backend.modules.project_branches.merged_history import Member, read_member
from backend.modules.project_branches.merged_mapping_state_repair import _utc
from backend.scripts.ontology.ontology_cli_db import create_ontology_cli_engine
from backend.scripts.repairs.repair_merged_branch_history import _refuse_conflicting_runs


def committed_copies(
    session: Session, member: Member, kind: str, after: uuid.UUID | None, limit: int
) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """The member's committed working copies of ``kind``: ``(working_id, logical_id)``."""

    cursor = "AND resource_id > :after" if after else ""
    return [
        (row.resource_id, row.logical_resource_id)
        for row in session.execute(
            text(
                "SELECT resource_id, logical_resource_id FROM project_branch_changes "
                "WHERE branch_id = :branch AND resource_kind = :kind "
                f"AND {WORKING_COPY_SQL} AND change_type <> 'deleted' "
                f"{cursor} ORDER BY resource_id LIMIT :limit"
            ),
            {"branch": member.branch.id, "kind": kind, "after": after, "limit": limit},
        )
    ]


def anything_stranded(session: Session, member: Member, fact: RebasedFact) -> bool:
    """Whether the residual branch holds any row of ``fact``'s table that names a target."""

    return bool(
        session.execute(
            text(
                f"SELECT 1 FROM {fact.table} WHERE project_branch_id = :residual "
                f"AND {fact.column} IS NOT NULL LIMIT 1"
            ),
            {"residual": member.residual_id},
        ).first()
    )


def _twins(
    session: Session, fact: RebasedFact, params: dict[str, Any]
) -> list[tuple[Any, Any, datetime | None]]:
    """``(stranded row, Main row, Main row's updated_at)`` per Main row with the fact's key."""

    if fact.twin is None:
        return []
    columns = SQLModel.metadata.tables[fact.table].c
    updated = "main.updated_at" if "updated_at" in columns else "NULL::timestamptz"
    keys = f" AND {key_match('main', 'fact', fact.table, fact.twin)}" if fact.twin else ""
    target = f" AND main.{fact.column} = copy.logical_id" if fact.match_target else ""
    return [
        (row[0], row[1], row[2])
        for row in session.execute(
            text(
                f"SELECT fact.{fact.branch_row_id}, main.{fact.branch_row_id}, {updated} "
                "FROM unnest(:working, :logical) AS copy(working_id, logical_id) "
                f"JOIN {fact.table} fact ON fact.{fact.column} = copy.working_id "
                "AND fact.project_branch_id = :residual "
                f"JOIN {fact.table} main ON {main_owned_sql('main', table=fact.table)}"
                f"{target}{keys}"
            ).bindparams(uuid_array("working"), uuid_array("logical")),
            params,
        )
    ]


def repair_batch(
    session: Session,
    member: Member,
    fact: RebasedFact,
    copies: list[tuple[uuid.UUID, uuid.UUID]],
    log: TextIO | None,
) -> dict[str, int]:
    """Move one batch of stranded facts to Main; the counts."""

    params: dict[str, Any] = {
        "residual": member.residual_id,
        "working": [working for working, _logical in copies],
        "logical": [logical for _working, logical in copies],
    }

    def write(kind: str, **fields: Any) -> None:
        if log is not None:
            log.write(json.dumps({"kind": kind, "table": fact.table, **fields}, default=str) + "\n")

    kept: list[Any] = []
    superseded: list[Any] = []
    for stranded, main_row, main_updated in _twins(session, fact, params):
        if main_updated is None or _utc(main_updated) > _utc(member.joined_at):
            kept.append(stranded)
            write("main_kept", branch_row=stranded, main_row=main_row)
        else:
            superseded.append(main_row)
    replaced = (
        session.execute(
            text(
                f"DELETE FROM {fact.table} main WHERE main.{fact.branch_row_id} = ANY(:rows) "
                f"AND {main_owned_sql('main', table=fact.table)} RETURNING to_jsonb(main.*)"
            ).bindparams(uuid_array("rows")),
            {"rows": superseded},
        )
        .scalars()
        .all()
    )
    for old in replaced:
        write("replaced_main_row", row=old)
    moved = session.execute(
        text(
            f"UPDATE {fact.table} AS fact SET {fact.column} = copy.logical_id, "
            f"{main_label_assignments(fact.table)} "
            "FROM unnest(:working, :logical) AS copy(working_id, logical_id) "
            f"WHERE fact.{fact.column} = copy.working_id AND fact.project_branch_id = :residual "
            f"AND fact.{fact.branch_row_id} <> ALL(:kept) "
            f"RETURNING fact.{fact.branch_row_id}, copy.working_id, copy.logical_id"
        ).bindparams(uuid_array("working"), uuid_array("logical"), uuid_array("kept")),
        {**params, "kept": kept},
    ).all()
    for row_id, working, logical in moved:
        write("moved", row=row_id, working_copy=working, logical=logical, column=fact.column)
    return {"moved": len(moved), "main_kept": len(kept), "replaced": len(replaced)}


def run_repair(
    session: Session,
    branch_id: uuid.UUID,
    *,
    batch_size: int,
    apply: bool,
    log: TextIO | None = None,
    out: TextIO = sys.stdout,
) -> dict[str, Any]:
    """Every batch, committed (``apply``) or rolled back; the summary."""

    end = session.commit if apply else session.rollback
    try:
        member = read_member(session, branch_id)
    except ValueError as refused:
        raise SystemExit(str(refused)) from refused
    if member.residual_id is None:
        raise SystemExit(f"branch {branch_id} has no residual branch: nothing was evicted")
    # End the read's transaction: every batch is its own, committed or rolled back.
    session.rollback()
    mode = "apply" if apply else "dry_run"
    totals: dict[str, dict[str, int]] = {}
    for fact in REBASED_FACTS:
        name = f"{fact.table}.{fact.column}"
        counts = totals.setdefault(name, {"moved": 0, "main_kept": 0, "replaced": 0})
        if not anything_stranded(session, member, fact):
            continue
        after: uuid.UUID | None = None
        while copies := committed_copies(session, member, fact.kind, after, batch_size):
            started = time.monotonic()
            _refuse_conflicting_runs(session, member)
            batch = repair_batch(session, member, fact, copies, log)
            end()
            for key, value in batch.items():
                counts[key] += value
            after = copies[-1][0]
            if any(batch.values()):
                line = {"fact": name, "copies": len(copies), **batch}
                line["seconds"] = round(time.monotonic() - started, 2)
                print(json.dumps(line), file=out, flush=True)
            if log is not None:
                log.flush()
    summary = {
        "mode": mode,
        "branch_id": str(branch_id),
        "residual_branch_id": str(member.residual_id),
        "totals": {name: counts for name, counts in totals.items() if any(counts.values())},
    }
    print(json.dumps(summary), file=out, flush=True)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--branch-id", required=True, type=uuid.UUID)
    parser.add_argument("--batch-size", type=int, default=2000)
    parser.add_argument("--apply", action="store_true", help="write; default is a dry run")
    parser.add_argument("--log-file", default=None, help="JSON lines of every row touched")
    args = parser.parse_args()

    register_models()
    engine = create_ontology_cli_engine()
    # Replaced Main rows are logged in full (the undo record): owner-only file.
    log = (
        os.fdopen(os.open(args.log_file, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "a")
        if args.log_file
        else None
    )
    try:
        with engine.connect() as connection, Session(bind=connection) as session:
            run_repair(
                session, args.branch_id, batch_size=args.batch_size, apply=args.apply, log=log
            )
    finally:
        if log is not None:
            log.close()


if __name__ == "__main__":
    main()
