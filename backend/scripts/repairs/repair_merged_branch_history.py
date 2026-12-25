"""Carry a merged branch's history to Main as the current merge would (dry run by default).

Why: the merge now promotes whole-branch history it used to leave with the
branch: settled identity-resolution review, and annotations, run history,
evidence and engagement plans (``merged_history.PROMOTED_HISTORY_TABLES``).
A branch merged before holds those rows under its label: Main never saw them,
and compaction's purge of the member would delete them. That purge now refuses
such a member (``merged_history.require_promoted``) and compaction pauses on it
until this repair has run.

Scope: one merged branch (a ``project_main_members`` row in state ``member``).
Refused while a merge of the project, or a compaction of this member, is
active, and (per resolution batch) while a resolution run of the project is.

What ``--apply`` writes, in the flip's order and with the flip's code:

1. Settled resolution review: ``repair_merged_resolution_decisions`` (same
   batches, same log lines), when any resolution table is selected.
2. Each annotation table (``merge_annotations``), per asset kind: the member's
   rows are planned once (working copies re-pointed through the member's and
   its residual branch's ledgers; duplicates keep the newest) and applied in
   committed id windows of ``--batch-size`` rows. A Main row with the same key
   is resolved by the table's policy, with one difference from a merge: a Main
   row edited after the member joined Main keeps its key where the table's
   ``main_edit_wins`` says so (it is newer than the branch's).
3. The member's engagement plans, their merge gate cleared.

Every batch prints one JSON line (table, kind, window, counts, seconds).
``--log-file`` gets the resolution repair's lines, the full row of every Main
row a branch row replaced (``replaced_main_row``, before it is deleted) and
every branch row a Main row kept its key against (``main_kept``). A dry run
executes each batch and rolls it back, so its counts are per batch against the
unchanged database (a table whose parent rows the repair itself promotes, such
as an automation run's nodes, counts only rows whose parent is Main already).
The summary's ``pending`` is compaction's guard measurement, in one transaction
that is rolled back: in a dry run exactly what ``--apply`` would promote per
table, after ``--apply`` what remains (empty when done). A re-run is a no-op.

Usage:
    python -m backend.scripts.repairs.repair_merged_branch_history \\
        --branch-id <merged branch uuid> [--tables t1 t2 ...] [--batch-size 2000] \\
        [--apply] [--log-file repair.jsonl]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from typing import Any, TextIO

from sqlalchemy import text
from sqlmodel import Session

from backend.models.project_branches import BRANCH_RUN_STATUSES
from backend.models.project_main_members import COMPACTION_RUN_STATUSES
from backend.models.registry import register_models
from backend.modules.project_branches.merge_annotations import Retroactive
from backend.modules.project_branches.merged_history import (
    PROMOTED_HISTORY_TABLES,
    RESOLUTION_TABLES,
    Member,
    labelled_counts,
    pending_promotions,
    promote_member_annotations,
    promoted_rows,
    read_member,
)
from backend.scripts.repairs import repair_merged_resolution_decisions as decisions_repair
from backend.scripts.ontology.ontology_cli_db import create_ontology_cli_engine


def _refuse_conflicting_runs(session: Session, member: Member) -> None:
    """A merge of the project writes the same Main rows; compaction purges the member."""

    session.execute(text("SET LOCAL lock_timeout = '10s'"))
    merges = session.execute(
        text(
            "SELECT count(*) FROM project_branch_merge_runs WHERE project_id = :project "
            "AND status = ANY(:active)"
        ),
        {"project": member.branch.project_id, "active": list(BRANCH_RUN_STATUSES.active)},
    ).scalar_one()
    compactions = session.execute(
        text(
            "SELECT count(*) FROM project_main_compaction_runs WHERE branch_id = :branch "
            "AND status = ANY(:active)"
        ),
        {"branch": member.branch.id, "active": list(COMPACTION_RUN_STATUSES.active)},
    ).scalar_one()
    if merges or compactions:
        raise SystemExit(
            f"{merges} branch run(s) of the project and {compactions} compaction run(s) of "
            "this branch are active; retry after them"
        )


def _json(value: Any) -> Any:
    return str(value) if isinstance(value, uuid.UUID) else value


def run_repair(
    session: Session,
    branch_id: uuid.UUID,
    *,
    tables: tuple[str, ...] = PROMOTED_HISTORY_TABLES,
    batch_size: int,
    apply: bool,
    log: TextIO | None = None,
    out: TextIO = sys.stdout,
) -> dict[str, Any]:
    """Every batch, committed (``apply``) or rolled back; the summary.

    ``session`` must hold one connection for the whole run: the plans and the
    working-copy maps are temp tables every batch reads.
    """

    unknown = sorted(set(tables) - set(PROMOTED_HISTORY_TABLES))
    if unknown:
        raise SystemExit(f"not a promoted history table: {', '.join(unknown)}")
    end = session.commit if apply else session.rollback
    try:
        member = read_member(session, branch_id)
    except ValueError as refused:
        raise SystemExit(str(refused)) from refused
    _refuse_conflicting_runs(session, member)
    mode = "apply" if apply else "dry_run"
    before = labelled_counts(session, branch_id, tables)
    session.rollback()
    print(json.dumps({"mode": mode, "branch_id": str(branch_id), "labelled": before}), file=out)
    out.flush()

    totals: dict[str, int] = {}
    if any(table in tables for table in RESOLUTION_TABLES):
        resolution = decisions_repair.run_repair(
            session, branch_id, batch_size=batch_size, apply=apply, log=log, out=out
        )
        totals.update(resolution["totals"])

    def write_log(kind: str, table: str, **fields: Any) -> None:
        if log is not None:
            log.write(json.dumps({"kind": kind, "table": table, **fields}, default=str) + "\n")

    def replaced(table: str, rows: list[Any]) -> None:
        for row in rows:
            write_log("replaced_main_row", table, row=row)

    def kept(table: str, pairs: list[tuple[uuid.UUID, uuid.UUID]]) -> None:
        for branch_row, main_row in pairs:
            write_log("main_kept", table, branch_row=str(branch_row), main_row=str(main_row))

    retroactive = Retroactive(joined_at=member.joined_at, on_replaced=replaced, on_kept=kept)
    started = time.monotonic()

    def before_batch() -> None:
        nonlocal started
        started = time.monotonic()
        _refuse_conflicting_runs(session, member)

    def after_batch(table: str, kind: str | None, window: Any, counts: dict[str, int]) -> None:
        end()
        line = {
            "table": table,
            "kind": kind,
            "window": [_json(bound) for bound in window] if window else None,
            **{name: value for name, value in counts.items() if value},
            "seconds": round(time.monotonic() - started, 2),
        }
        print(json.dumps(line), file=out)
        out.flush()
        if log is not None:
            log.flush()

    annotations = promote_member_annotations(
        session,
        member,
        tables=tables,
        batch_size=batch_size,
        retroactive=retroactive,
        after_plan=session.commit,
        before_batch=before_batch,
        after_batch=after_batch,
    )
    for name, value in annotations.items():
        totals[name] = totals.get(name, 0) + value
    summary: dict[str, Any] = {
        "mode": mode,
        "branch_id": str(branch_id),
        "promoted": promoted_rows(totals),
        "conflicts": {
            name: value
            for name, value in totals.items()
            if value and (name == "conflicts" or name.endswith((".main_kept", ".replaced")))
        },
        "totals": {name: value for name, value in totals.items() if value},
        "labelled_before": before,
        "labelled_after": labelled_counts(session, branch_id, tables),
    }
    # What compaction's guard measures, in one transaction it rolls back: in a
    # dry run exactly what --apply would promote (a batch's counts cannot see
    # parents an earlier rolled-back batch promoted); after --apply, empty.
    summary["pending"] = pending_promotions(session, branch_id)
    session.rollback()
    print(json.dumps(summary), file=out, flush=True)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--branch-id", required=True, type=uuid.UUID)
    parser.add_argument(
        "--tables", nargs="+", default=list(PROMOTED_HISTORY_TABLES), metavar="TABLE"
    )
    parser.add_argument("--batch-size", type=int, default=2000)
    parser.add_argument("--apply", action="store_true", help="write; default is a dry run")
    parser.add_argument("--log-file", default=None, help="JSON lines of rows replaced or kept")
    args = parser.parse_args()

    register_models()
    engine = create_ontology_cli_engine()
    log = open(args.log_file, "a", encoding="utf-8") if args.log_file else None
    try:
        with engine.connect() as connection, Session(bind=connection) as session:
            run_repair(
                session,
                args.branch_id,
                tables=tuple(args.tables),
                batch_size=args.batch_size,
                apply=args.apply,
                log=log,
            )
    finally:
        if log is not None:
            log.close()


if __name__ == "__main__":
    main()
