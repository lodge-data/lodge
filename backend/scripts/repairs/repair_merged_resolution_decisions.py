"""Carry a merged branch's settled resolution history to Main (dry run by default).

Why: a layered merge before ``merge_resolution_history`` left the branch's
identity-resolution decisions, runs, candidate evidence and merge history
labelled with the branch. Main never saw them, so Main's next resolution run
treats every pair a reviewer accepted or rejected ("not a match", protected) as
unsettled and may re-propose or auto-merge it; and compaction's purge of the
member branch deletes them for good. Merges now promote them in the flip; this
script runs the same batches (``merge_resolution_history``) for a branch merged
before, including one whose resolution chain was relabelled to Main by hand
and whose memberships were already re-pointed at Main rows.

``repair_merged_branch_history`` runs this first, then carries the member's
other promoted history; prefer it for a whole member.

Scope: one merged branch (a ``project_main_members`` row in state ``member``;
a ``compacted`` member has been purged and has nothing left to carry).

What ``--apply`` writes, one committed batch of ``--batch-size`` settled
decisions at a time (keyset order by id over a snapshot taken at the start),
each batch holding the project's revision lock and refused while a resolution
run of the project is active:

1. Settled branch decisions whose endpoints Main can see: entity ids (and the
   ids in ``pair_key``) re-pointed from working copies to Main rows (the
   branch's and its residual branch's ledgers), label cleared. Where two of
   the branch's decisions name one pair once re-pointed, one wins by
   ``merge_resolution_queue``'s rule (ranked over the whole branch first, so
   batching cannot change it). A branch
   decision replaces Main's open proposal for the pair (the proposal's full row
   is logged, then deleted). A pair Main settled before the repair keeps Main's
   decision; a different outcome is counted as a conflict and logged (a
   decision an earlier repair promoted counts as Main's: use
   ``correct_merged_decision_collisions`` for pairs it settled wrongly). Rows
   naming a decision that stays behind are re-pointed at the one on Main.
2. Finished branch resolution runs that the promoted decisions, their
   candidates or Main's revisions cite, with their contract re-pointed at
   Main's version.
3. Candidate evidence of promoted decisions, and merge history of promoted
   merges (keeper re-pointed).

After the last batch, the effective-membership cache and merge history without
a decision are updated in one more committed statement each.

Every batch prints one JSON line (counts, cursor, seconds); ``--log-file`` gets
one JSON line per decision planned (``id``, ``winner_id``, ``main_loser_id``,
``conflict``), and the full row of every Main proposal deleted. A dry run
executes each batch and rolls it back: its counts are per batch against the
unchanged database, and the final effective-cache count is 0.

Usage:
    python -m backend.scripts.repairs.repair_merged_resolution_decisions \\
        --branch-id <merged branch uuid> [--batch-size 2000] [--apply] \\
        [--log-file repair.jsonl]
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

from backend.models.knowledge.identity_resolution import ACTIVE_RESOLUTION_RUN_STATUSES
from backend.models.project_branches import ProjectBranch
from backend.modules.ontology.identity_resolution.revisions.revision_helpers import (
    lock_entity_graph_revision_project,
)
from backend.modules.project_branches.merge_layered_progress import ignore
from backend.modules.project_branches.merge_resolution_history import (
    PLAN,
    SETTLED,
    finish,
    plan_batch,
    prepare,
    promote_batch,
)
from backend.scripts.ontology.ontology_cli_db import create_ontology_cli_engine


def _member(session: Session, branch_id: uuid.UUID) -> tuple[ProjectBranch, uuid.UUID | None]:
    row = session.execute(
        text(
            "SELECT state, residual_branch_id FROM project_main_members WHERE branch_id = :branch"
        ),
        {"branch": branch_id},
    ).one_or_none()
    if row is None:
        raise SystemExit(f"branch {branch_id} has not been merged into Main")
    if row.state != "member":
        raise SystemExit(f"branch {branch_id} is {row.state}: its history was already purged")
    branch = session.get(ProjectBranch, branch_id)
    assert branch is not None
    return branch, row.residual_branch_id


def _inventory(session: Session, branch_id: uuid.UUID) -> dict[str, Any]:
    params = {"branch": branch_id}
    statuses = session.execute(
        text(
            "SELECT status, protected, count(*) FROM entity_resolution_decisions "
            "WHERE project_branch_id = :branch GROUP BY status, protected ORDER BY 1, 2"
        ),
        params,
    ).all()
    counts = {
        table: int(
            session.execute(
                text(f"SELECT count(*) FROM {table} WHERE project_branch_id = :branch"), params
            ).scalar_one()
        )
        for table in (
            "entity_resolution_runs",
            "entity_resolution_candidates",
            "entity_merge_history",
        )
    }
    return {
        "decisions": {
            f"{status}{' protected' if protected else ''}": int(count)
            for status, protected, count in statuses
        },
        **counts,
    }


def guard(session: Session, branch: ProjectBranch) -> None:
    """Hold the project's revision lock; refuse while a resolution run may write."""

    session.execute(text("SET LOCAL lock_timeout = '10s'"))
    lock_entity_graph_revision_project(
        session, tenant_id=branch.tenant_id, project_id=branch.project_id
    )
    active = session.execute(
        text(
            "SELECT count(*) FROM entity_resolution_runs WHERE project_id = :project "
            "AND status = ANY(:active)"
        ),
        {"project": branch.project_id, "active": list(ACTIVE_RESOLUTION_RUN_STATUSES)},
    ).scalar_one()
    if active:
        raise SystemExit(f"{active} resolution runs of the project are active; retry after them")


def _log_plan(session: Session, log: TextIO | None) -> None:
    if log is None:
        return
    for row in session.execute(
        text(f"SELECT id, winner_id, main_loser_id, conflict FROM {PLAN} ORDER BY id")
    ):
        log.write(json.dumps({"kind": "decision", **{k: str(v) for k, v in row._mapping.items()}}))
        log.write("\n")
    for row in session.execute(
        text(
            "SELECT to_jsonb(main) AS row FROM entity_resolution_decisions main "
            f"JOIN {PLAN} plan ON plan.main_loser_id = main.id"
        )
    ):
        log.write(json.dumps({"kind": "deleted_main_proposal", "row": row.row}) + "\n")
    log.flush()


def run_repair(
    session: Session,
    branch_id: uuid.UUID,
    *,
    batch_size: int,
    apply: bool,
    log: TextIO | None = None,
    out: TextIO = sys.stdout,
) -> dict[str, Any]:
    """Every batch, committed (``apply``) or rolled back; the summary.

    ``session`` must hold one connection for the whole run: the snapshot, the
    working-copy map and the contract map are temp tables every batch reads.
    """

    end = session.commit if apply else session.rollback
    branch, residual_id = _member(session, branch_id)
    before = _inventory(session, branch_id)
    mode = "apply" if apply else "dry_run"
    print(json.dumps({"mode": mode, "before": before}), file=out)
    queued = prepare(session, branch, residual_id=residual_id, flip=False, batch_size=batch_size)
    session.commit()
    totals: dict[str, int] = {"queued_decisions": queued}
    after: uuid.UUID | None = None
    while True:
        started = time.monotonic()
        guard(session, branch)
        cursor = plan_batch(session, after=after, limit=batch_size)
        if cursor is None:
            end()
            break
        _log_plan(session, log)
        counts = promote_batch(session, branch_id, ignore)
        end()
        for name, value in counts.items():
            totals[name] = totals.get(name, 0) + value
        line = {"after": str(after) if after else None, "cursor": str(cursor), **counts}
        print(json.dumps({**line, "seconds": round(time.monotonic() - started, 2)}), file=out)
        out.flush()
        after = cursor
    guard(session, branch)
    for name, value in finish(session, branch_id, ignore).items():
        totals[name] = totals.get(name, 0) + value
    end()
    summary = {
        "mode": mode,
        "branch_id": str(branch_id),
        "settled_statuses": list(SETTLED),
        "totals": totals,
        "before": before,
        "left_on_branch": _inventory(session, branch_id),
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
    parser.add_argument("--log-file", default=None, help="JSON lines of every decision touched")
    args = parser.parse_args()

    engine = create_ontology_cli_engine()
    log = open(args.log_file, "a", encoding="utf-8") if args.log_file else None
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
