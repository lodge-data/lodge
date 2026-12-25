"""Give Main the winning decision of a merged branch where promotion kept another one.

Dry run by default.

Why: two decisions of one branch can name the same pair only once working
copies are re-pointed to their Main rows (one keyed by a working copy, one by
the logical id). Promotion used to keep whichever it promoted first, in id
order across batches, then treat that row as a decision Main had settled
before the merge: the other, often a newer protected human rejection, was
logged as a conflict and left on the branch. Promotion now ranks each pair's
decisions over the whole branch (``merge_resolution_queue``); this script
corrects a member promoted before that.

Which pairs: for each pair, the member's winning settled decision still on the
branch (ranked and re-pointed exactly as promotion does) against the settled
Main decision of the same re-pointed pair, when the Main row came from this
member's promotion rather than being a decision Main held before the merge.
Promotion keeps a decision's own ``created_at`` and never writes a decision it
does not promote, so a Main row created before the branch was forked
(``project_branches.created_at``) or after the member joined Main
(``project_main_members.joined_at``) is Main's own and is never touched.
Inside that window a decision made on Main itself cannot be told apart from a
promoted one by the database alone: pass the promotion's ``--log-file`` as
``--repair-log`` to require that the Main row is one the promotion logged as a
winner (``id == winner_id``). The branch's run evidence cannot decide it
either: promotion relabels a branch run to Main or clears the decision's link
to it.

For such a pair, by promotion's rule:

- ``correct``: the outcomes differ and the branch decision wins (an outcome
  beats ``superseded`` whatever the times; otherwise the last edit, then
  protected; a full tie keeps Main's). The Main row takes the branch
  decision's outcome and review: status, entity ids and winner/retired ids
  (working copies re-pointed to Main rows), snapshots, evidence, reviewer,
  note, prediction, disposition, ``updated_at``, and its resolution run when
  Main can see that run (cleared otherwise, as promotion does); protected when
  any branch decision of the pair with that outcome is. Its id, ``pair_key``
  and ``created_at`` stay, so everything that already names it keeps doing so.
- ``protect``: Main's outcome stands (it wins, or the outcomes agree) but a
  branch decision with the same outcome is protected and Main's row is not:
  only ``protected`` is set. An agreeing decision never downgrades or
  rewrites Main's.
- otherwise the pair is left alone (``main_kept`` with the reason).

For ``correct`` and ``protect`` pairs, rows that still name one of the pair's
branch decisions (candidates, revision memberships, merge history, the
effective-membership cache) are re-pointed at the Main row. Everything runs in
one transaction holding the project's revision lock (refused while a
resolution run of the project is active). The branch decisions stay with the
branch; compaction purges them.

The summary counts every ``(before -> after)`` transition and every reason a
pair was left alone. ``--log-file`` gets one JSON line per changed pair with
the action, the branch row and the Main row before and after (full rows), and
one per pair left alone with the reason (``main_kept``). A dry run writes the
same log, then rolls back.

Usage:
    python -m backend.scripts.repairs.correct_merged_decision_collisions \\
        --branch-id <merged branch uuid> [--repair-log repair.jsonl] [--apply] \\
        [--log-file correct.jsonl]
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from collections import Counter
from pathlib import Path
from typing import Any, TextIO

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import main_owned_sql
from backend.models.registry import register_models
from backend.modules.project_branches.merge_layered_plan import uuid_array
from backend.modules.project_branches.merge_layered_progress import rowcount
from backend.modules.project_branches.merge_layered_references import create_remap
from backend.modules.project_branches.merge_resolution_history import (
    DECISION_REFERENCES,
    EFFECTIVE_REFERENCE,
)
from backend.modules.project_branches.merge_resolution_queue import (
    QUEUE,
    SETTLED,
    rank_key,
    stage_queue,
)
from backend.modules.project_branches.merged_history import Member, read_member
from backend.scripts.ontology.ontology_cli_db import create_ontology_cli_engine
from backend.scripts.repairs.repair_merged_resolution_decisions import guard

PAIRS = "_decision_collision_pairs"
#: Verdicts that write the Main row.
ACTIONS = "('correct', 'protect')"
#: Branch decision -> the Main row its pair's references move to.
MOVES = "_decision_collision_moves"
_BATCH = 5_000
#: Every column the Main row takes from the branch decision as stored.
_COPIED = (
    "status",
    "source_entity_snapshot",
    "candidate_entity_snapshot",
    "source_kind",
    "evidence_label",
    "evidence_value",
    "proposed_by_run_id",
    "proposed_by_run_node_id",
    "decided_by",
    "decided_at",
    "decision_note",
    "predicted_outcome",
    "predicted_confidence",
    "prediction_metadata",
    "resolved_outcome",
    "resolution_disposition",
    "updated_at",
)
#: Re-pointed through the member's ledgers (``QUEUE`` holds them re-pointed).
_REPOINTED = ("source_entity_id", "candidate_entity_id", "winner_entity_id", "retired_entity_id")


def promoted_winners(path: Path) -> set[uuid.UUID]:
    """Decisions a promotion log names as promoted (``id == winner_id``)."""

    promoted: set[uuid.UUID] = set()
    with path.open(encoding="utf-8") as lines:
        for line in lines:
            row = json.loads(line)
            if row.get("kind") == "decision" and row.get("id") == row.get("winner_id"):
                promoted.add(uuid.UUID(row["id"]))
    return promoted


def _find(session: Session, member: Member, promoted: set[uuid.UUID] | None) -> None:
    """``PAIRS``: every branch winner whose pair Main settled, with the verdict."""

    session.execute(text(f"DROP TABLE IF EXISTS {PAIRS}"))
    session.execute(
        text(
            f"CREATE TEMP TABLE {PAIRS} ON COMMIT DROP AS SELECT queued.id AS branch_row, "
            "main.id AS main_row, CASE "
            "WHEN main.created_at < :forked THEN 'main_before_fork' "
            "WHEN main.created_at > :joined THEN 'main_after_merge' "
            "WHEN CAST(:check_log AS boolean) AND NOT main.id = ANY(:promoted) "
            "THEN 'not_promoted_per_log' "
            f"WHEN queued.status <> main.status AND ({rank_key('queued')}) > ({rank_key('main')}) "
            "THEN 'correct' "
            f"WHEN NOT main.protected AND EXISTS (SELECT 1 FROM {QUEUE} agreeing WHERE "
            "agreeing.winner_id = queued.id AND agreeing.status = main.status "
            "AND agreeing.protected) THEN 'protect' "
            "WHEN queued.status = main.status THEN 'agrees' ELSE 'main_wins' END AS verdict "
            f"FROM {QUEUE} queued JOIN entity_resolution_decisions main "
            "ON main.project_id = queued.project_id "
            "AND main.tenant_id IS NOT DISTINCT FROM queued.tenant_id "
            "AND main.entity_type_name = queued.entity_type_name "
            f"AND main.pair_key = queued.pair_key AND {main_owned_sql('main')} "
            "AND main.status = ANY(:settled) "
            "WHERE queued.eligible AND queued.id = queued.winner_id"
        ).bindparams(uuid_array("promoted")),
        {
            "forked": member.branch.created_at,
            "joined": member.joined_at,
            "check_log": promoted is not None,
            "promoted": sorted(promoted or ()),
            "settled": list(SETTLED),
        },
    )


def _rows(session: Session, column: str) -> dict[str, Any]:
    """Full rows of the pairs' ``column`` decisions, by pair."""

    return {
        str(row.branch_row): row.row
        for row in session.execute(
            text(
                f"SELECT pairs.branch_row, to_jsonb(decision) AS row FROM {PAIRS} pairs "
                f"JOIN entity_resolution_decisions decision ON decision.id = pairs.{column} "
                f"WHERE pairs.verdict IN {ACTIONS}"
            )
        )
    }


def _correct(session: Session) -> dict[str, int]:
    """Main rows take their branch decision; the pairs' references follow."""

    assignments = ", ".join(
        [f"{column} = branch.{column}" for column in _COPIED]
        + ["protected = queued.promoted_protected"]
        + [f"{column} = queued.{column}" for column in _REPOINTED]
        + [
            "resolution_run_id = (SELECT run.id FROM entity_resolution_runs run WHERE "
            f"run.id = branch.resolution_run_id AND {main_owned_sql('run')})"
        ]
    )
    counts = {
        "corrected": rowcount(
            session.execute(
                text(
                    f"UPDATE entity_resolution_decisions main SET {assignments} FROM {PAIRS} "
                    f"pairs JOIN {QUEUE} queued ON queued.id = pairs.branch_row "
                    "JOIN entity_resolution_decisions branch ON branch.id = pairs.branch_row "
                    "WHERE main.id = pairs.main_row AND pairs.verdict = 'correct'"
                )
            )
        ),
        "protected": rowcount(
            session.execute(
                text(
                    f"UPDATE entity_resolution_decisions main SET protected = true FROM {PAIRS} "
                    "pairs WHERE main.id = pairs.main_row AND pairs.verdict = 'protect'"
                )
            )
        ),
    }
    session.execute(text(f"DROP TABLE IF EXISTS {MOVES}"))
    session.execute(
        text(
            f"CREATE TEMP TABLE {MOVES} ON COMMIT DROP AS SELECT queued.id AS loser, "
            f"pairs.main_row AS winner FROM {PAIRS} pairs JOIN {QUEUE} queued "
            f"ON queued.winner_id = pairs.branch_row WHERE pairs.verdict IN {ACTIONS}"
        )
    )
    for table, column in (*DECISION_REFERENCES, EFFECTIVE_REFERENCE):
        counts[f"repoint.{table}"] = rowcount(
            session.execute(
                text(
                    f"UPDATE {table} ref SET {column} = moves.winner FROM {MOVES} moves "
                    f"WHERE ref.{column} = moves.loser"
                )
            )
        )
    return counts


_ACTED = frozenset({"correct", "protect"})


def _label(row: dict[str, Any]) -> str:
    return f"{row['status']}{' protected' if row['protected'] else ''}"


def run_correction(
    session: Session,
    branch_id: uuid.UUID,
    *,
    apply: bool,
    promoted: set[uuid.UUID] | None = None,
    log: TextIO | None = None,
    out: TextIO = sys.stdout,
) -> dict[str, Any]:
    """Find and correct the member's pairs in one transaction; the summary."""

    try:
        member = read_member(session, branch_id)
    except ValueError as refused:
        raise SystemExit(str(refused)) from refused
    mode = "apply" if apply else "dry_run"
    guard(session, member.branch)
    create_remap(session, "entity", [branch_id, member.residual_id])
    queued = stage_queue(session, branch_id, on_commit_drop=True, batch_size=_BATCH)
    _find(session, member, promoted)
    verdicts = session.execute(
        text(f"SELECT branch_row, main_row, verdict FROM {PAIRS} ORDER BY branch_row")
    ).all()
    acted = {str(row.branch_row): row.verdict for row in verdicts if row.verdict in _ACTED}
    kept = Counter(row.verdict for row in verdicts if row.verdict not in _ACTED)
    before = _rows(session, "main_row")
    branch_rows = _rows(session, "branch_row")
    counts = _correct(session)
    after = _rows(session, "main_row")
    transitions: Counter[str] = Counter()
    for key, row in before.items():
        new = after[key]
        transitions[f"{_label(row)} -> {_label(new)}"] += 1
        if log is not None:
            line = {
                "kind": "correction",
                "action": acted[key],
                "mode": mode,
                "branch_row": branch_rows[key],
                "main_before": row,
                "main_after": new,
            }
            log.write(json.dumps(line, default=str) + "\n")
    if log is not None:
        for row in verdicts:
            if row.verdict not in _ACTED:
                line = {
                    "kind": "main_kept",
                    "mode": mode,
                    "branch_row": str(row.branch_row),
                    "main_row": str(row.main_row),
                    "reason": row.verdict,
                }
                log.write(json.dumps(line) + "\n")
        log.flush()
    if apply:
        session.commit()
    else:
        session.rollback()
    summary = {
        "mode": mode,
        "branch_id": str(branch_id),
        "residual_id": str(member.residual_id) if member.residual_id else None,
        "queued_decisions": queued,
        "pairs_main_settled": len(verdicts),
        "main_kept": dict(sorted(kept.items())),
        "transitions": dict(sorted(transitions.items())),
        "repair_log_checked": promoted is not None,
        **counts,
    }
    print(json.dumps(summary), file=out, flush=True)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--branch-id", required=True, type=uuid.UUID)
    parser.add_argument(
        "--repair-log",
        type=Path,
        default=None,
        help="the promotion's --log-file: also require the Main row to be a logged winner",
    )
    parser.add_argument("--apply", action="store_true", help="write; default is a dry run")
    parser.add_argument("--log-file", default=None, help="JSON lines of every pair corrected")
    args = parser.parse_args()

    register_models()
    promoted = promoted_winners(args.repair_log) if args.repair_log else None
    engine = create_ontology_cli_engine()
    log = open(args.log_file, "a", encoding="utf-8") if args.log_file else None
    try:
        with engine.connect() as connection, Session(bind=connection) as session:
            run_correction(session, args.branch_id, apply=args.apply, promoted=promoted, log=log)
    finally:
        if log is not None:
            log.close()


if __name__ == "__main__":
    main()
