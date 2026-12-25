"""Carry a merged branch's settled identity-resolution history to Main.

A branch's resolution chain reaches Main by fast-forward
(``merge_graph_revisions``), but the chain is only the outcome. Main's next
resolution run decides what it may merge from the reviewed decisions: a pair a
person accepted, or rejected as "not a match", is terminal and is never
re-adjudicated (``decisions/terminal_decisions.py``), and a decision counts only
while the run that recorded it is visible too. Left on the branch, those
decisions vanish from Main at the merge and are deleted by the purge, so Main's
next run would re-propose, and could merge, every pair a reviewer rejected.

After the resolution contracts, the flip promotes, in batches of settled
decisions (each statement bounded by the batch, so no statement grows with the
branch's review history):

- every *settled* decision (accepted, rejected, superseded) of the branch whose
  endpoints Main can see. Its entity ids, and the ids inside its ``pair_key``,
  are re-pointed from working copies to their Main rows. Open proposals stay
  with the branch: they belong to the cycle that raised them
  (``decisions/branch_visibility.py``).
- where two of the branch's decisions name one pair once re-pointed (one keyed
  by a working copy, one by the logical id), one wins by
  ``merge_resolution_queue``'s rule (an outcome over superseded, then the last
  edit; an agreeing protected decision keeps the winner protected), ranked over
  the whole branch before the first batch, so batching cannot change it.
- where Main held a decision for the same pair before this merge (in the same
  keyspace, or a person's decision in any keyspace): the branch's
  settled decision replaces Main's open proposal (the proposal is deleted). A
  decision Main has already *settled* is never deleted or overruled here:
  Main's row stays, the branch's stays behind, and a different outcome is
  reported as a conflict (readiness fails on it first,
  ``decision_conflict_check``). Rows naming a decision that did not reach Main
  (candidates, revision memberships, merge history, and after the last batch
  the effective-membership cache) are re-pointed at the one that did.
- every completed resolution run, including passes that found no duplicate,
  so Main retains the evidence that the branch's entities were resolved;
  and the other finished runs the promoted decisions, their candidates and
  Main's revisions cite (``source_run_id`` and ``metadata_json.source_run_ids``),
  with their contract re-pointed at Main's version of it (a branch contract
  version stays behind; its policy reached Main as a new version,
  ``merge_resolution_contracts``).
- the candidate evidence of promoted decisions, and the merge history of
  promoted merges (keeper re-pointed to the Main row).

Everything runs in the flip transaction, so a failed merge rolls it back.
``backend/scripts/repairs/repair_merged_resolution_decisions.py`` runs the same batches,
each committed, for a branch merged before this existed.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.db.row_security_joins import row_security_from
from backend.core.ontology.branch_visibility import main_owned_sql
from backend.models.knowledge.entity_resolution_decisions import (
    governs_keyspace_sql,
    human_decision_sql,
)
from backend.models.knowledge.identity_resolution import (
    TERMINAL_RESOLUTION_RUN_STATUSES,
    EntityResolutionContract,
)
from backend.models.project_branches import ProjectBranch
from backend.modules.project_branches.branch_checks_global import check
from backend.modules.project_branches.merge_layered_plan import uuid_array
from backend.modules.project_branches.merge_layered_progress import StatementDone, rowcount
from backend.modules.project_branches.merge_layered_recheck import ENTITY_REMAP
from backend.modules.project_branches.merge_layered_references import create_remap
from backend.modules.project_branches.merge_resolution_contracts import main_contract
from backend.modules.project_branches.merge_resolution_queue import (
    QUEUE,
    SETTLED,
    UUID_PATTERN,
    remap_join,
    stage_queue,
)

BATCH_SIZE = 5_000
#: One batch: each decision's re-pointed columns and the decision that wins its pair.
PLAN = "_resolution_decision_plan"
#: Branch contract version -> Main's version of the same lineage.
CONTRACTS = "_resolution_contract_map"
#: Runs Main's revisions cite.
REVISION_RUNS = "_resolution_revision_runs"
#: Decision ids that did not reach Main -> the decision that did.
LOSERS = "_resolution_decision_losers"

#: Rows that name a decision (indexed on it); a loser's references move to its winner.
DECISION_REFERENCES = (
    ("entity_resolution_candidates", "decision_id"),
    ("entity_graph_revision_memberships", "source_decision_id"),
    ("entity_merge_history", "decision_id"),
)
#: Not indexed on the decision: re-pointed once, after the last batch.
EFFECTIVE_REFERENCE = ("entity_graph_effective_memberships", "source_decision_id")


def prepare(
    session: Session,
    branch: ProjectBranch,
    *,
    residual_id: uuid.UUID | None,
    flip: bool,
    batch_size: int = BATCH_SIZE,
) -> int:
    """Stage what every batch shares; the settled decisions to promote.

    ``flip`` reuses the flip's entity remap and drops everything at its commit;
    the repair builds its own remap and keeps the tables across its commits.
    """

    if not flip:
        create_remap(session, "entity", [branch.id, residual_id], on_commit_drop=False)
    drop = "ON COMMIT DROP " if flip else ""
    for table in (CONTRACTS, REVISION_RUNS, LOSERS):
        session.execute(text(f"DROP TABLE IF EXISTS {table}"))
    queued = stage_queue(session, branch.id, on_commit_drop=flip, batch_size=batch_size)
    session.execute(
        text(
            f"CREATE TEMP TABLE {CONTRACTS} (branch_id uuid PRIMARY KEY, main_id uuid NOT NULL) "
            f"{drop}"
        )
    )
    targets = []
    for contract in session.exec(
        select(EntityResolutionContract)
        .where(col(EntityResolutionContract.project_branch_id) == branch.id)
        .where(col(EntityResolutionContract.project_id) == branch.project_id)
        .execution_options(include_all_project_branches=True)
    ).all():
        main = main_contract(session, contract)
        if main is not None:
            targets.append((contract.id, main.id))
    if targets:
        session.execute(
            text(
                f"INSERT INTO {CONTRACTS} SELECT * FROM unnest(:branch_ids, :main_ids)"
            ).bindparams(uuid_array("branch_ids"), uuid_array("main_ids")),
            {
                "branch_ids": [branch_id for branch_id, _ in targets],
                "main_ids": [main_id for _, main_id in targets],
            },
        )
    session.execute(
        text(
            f"CREATE TEMP TABLE {REVISION_RUNS} {drop}AS SELECT DISTINCT cited.run_id FROM "
            "entity_graph_revisions revision CROSS JOIN LATERAL (SELECT revision.source_run_id "
            "AS run_id UNION ALL SELECT value::uuid FROM jsonb_array_elements_text(CASE WHEN "
            "jsonb_typeof(revision.metadata_json -> 'source_run_ids') = 'array' THEN "
            "revision.metadata_json -> 'source_run_ids' ELSE '[]'::jsonb END) AS ids(value) "
            f"WHERE value ~ '{UUID_PATTERN}') cited WHERE revision.project_id = :project "
            f"AND {main_owned_sql('revision')} AND cited.run_id IS NOT NULL"
        ),
        {"project": branch.project_id},
    )
    session.execute(
        text(f"CREATE TEMP TABLE {LOSERS} (loser uuid NOT NULL, winner uuid NOT NULL) {drop}")
    )
    return queued


def plan_batch(session: Session, *, after: uuid.UUID | None, limit: int) -> uuid.UUID | None:
    """Plan the next ``limit`` queued decisions after ``after``; the batch's last id.

    ``None`` means the queue is exhausted. The cursor is the batch's, not the
    plan's: a batch whose decisions all stay behind still advances. Each pair's
    branch winner was ranked over the whole queue (``stage_queue``); a Main
    decision counts only when it is not one of the queue's, so a decision an
    earlier batch promoted never overrules a newer one of the same branch.
    """

    ids = list(
        session.execute(
            text(
                f"SELECT id FROM {QUEUE} WHERE (CAST(:after AS uuid) IS NULL OR id > :after) "
                "ORDER BY id LIMIT :limit"
            ),
            {"after": after, "limit": limit},
        ).scalars()
    )
    if not ids:
        return None
    session.execute(text(f"DROP TABLE IF EXISTS {PLAN}"))
    session.execute(
        text(
            f"CREATE TEMP TABLE {PLAN} ON COMMIT DROP AS "
            "WITH judged AS (SELECT queued.*, main.id AS main_id, "
            "main.status = ANY(:settled) AS main_settled, main.status AS main_status "
            f"FROM {QUEUE} queued LEFT JOIN LATERAL (SELECT main.id, main.status "
            "FROM entity_resolution_decisions main "
            "WHERE main.project_id = queued.project_id "
            "AND main.tenant_id IS NOT DISTINCT FROM queued.tenant_id "
            f"AND main.pair_key = queued.pair_key AND {main_owned_sql('main')} "
            f"AND NOT EXISTS (SELECT 1 FROM {QUEUE} mine WHERE mine.id = main.id) "
            # A person's decision on Main holds the pair in every keyspace.
            f"AND {governs_keyspace_sql('main', 'queued.entity_type_name')} "
            f"ORDER BY {human_decision_sql('main')} DESC, "
            "main.entity_type_name = queued.entity_type_name DESC LIMIT 1) main ON true "
            "WHERE queued.id = ANY(:ids) AND queued.eligible) "
            "SELECT judged.id, judged.tenant_id, judged.project_id, judged.entity_type_name, "
            "judged.status, judged.resolution_run_id, judged.source_entity_id, "
            "judged.candidate_entity_id, judged.winner_entity_id, judged.retired_entity_id, "
            "judged.pair_key, judged.promoted_protected AS protected, judged.main_id, "
            # A decision Main held before this merge keeps the pair.
            "CASE WHEN main_settled THEN main_id ELSE judged.winner_id END AS winner_id, "
            "CASE WHEN judged.id = judged.winner_id AND main_id IS NOT NULL "
            "AND NOT main_settled THEN main_id END AS main_loser_id, "
            "COALESCE(judged.id = judged.winner_id AND main_settled "
            "AND main_status <> judged.status, false) AS conflict FROM judged"
        ).bindparams(uuid_array("ids")),
        {"ids": ids, "settled": list(SETTLED)},
    )
    session.execute(text(f"CREATE UNIQUE INDEX ON {PLAN} (id)"))
    session.execute(text(f"ANALYZE {PLAN}"))
    return ids[-1]


def promote_batch(session: Session, branch_id: uuid.UUID, done: StatementDone) -> dict[str, int]:
    """Apply one planned batch: winners promoted, losers' references re-pointed."""

    params = {"branch": branch_id, "terminal": list(TERMINAL_RESOLUTION_RUN_STATUSES)}
    counts: dict[str, int] = {}

    def run(name: str, statement: str) -> None:
        counts[name] = rowcount(session.execute(text(statement), params))
        done(f"flip.resolution_history.{name}", counts[name])

    session.execute(
        text(
            f"INSERT INTO {LOSERS} SELECT id, winner_id FROM {PLAN} WHERE id <> winner_id "
            f"UNION ALL SELECT main_loser_id, id FROM {PLAN} WHERE main_loser_id IS NOT NULL"
        )
    )
    batch_losers = (
        f"(SELECT id AS loser, winner_id AS winner FROM {PLAN} WHERE id <> winner_id "
        f"UNION ALL SELECT main_loser_id, id FROM {PLAN} WHERE main_loser_id IS NOT NULL)"
    )
    for table, column in DECISION_REFERENCES:
        run(
            f"repoint.{table}",
            f"UPDATE {table} ref SET {column} = losers.winner FROM {batch_losers} losers "
            f"WHERE ref.{column} = losers.loser",
        )
    run(
        "main_proposals_replaced",
        f"DELETE FROM entity_resolution_decisions main USING {PLAN} plan "
        "WHERE main.id = plan.main_loser_id",
    )
    run(
        "decisions",
        "UPDATE entity_resolution_decisions decision SET project_branch_id = NULL, "
        "source_entity_id = plan.source_entity_id, candidate_entity_id = "
        "plan.candidate_entity_id, winner_entity_id = plan.winner_entity_id, "
        "retired_entity_id = plan.retired_entity_id, pair_key = plan.pair_key, "
        "protected = plan.protected "
        f"FROM {PLAN} plan WHERE decision.id = plan.id AND plan.id = plan.winner_id",
    )
    counts["conflicts"] = int(
        session.execute(text(f"SELECT count(*) FROM {PLAN} WHERE conflict")).scalar_one()
    )
    # Referenced terminal runs follow their decisions, candidates or revisions.
    run(
        "runs",
        "UPDATE entity_resolution_runs run SET project_branch_id = NULL, "
        "contract_id = COALESCE(map.main_id, run.contract_id), contract_version = "
        "COALESCE(main_contract.version, run.contract_version) FROM entity_resolution_runs "
        f"promoted LEFT JOIN {CONTRACTS} map ON map.branch_id = promoted.contract_id "
        "LEFT JOIN entity_resolution_contracts main_contract ON main_contract.id = map.main_id "
        "WHERE run.id = promoted.id AND promoted.project_branch_id = :branch "
        "AND promoted.status = ANY(:terminal) AND (map.main_id IS NOT NULL OR EXISTS (SELECT 1 "
        "FROM entity_resolution_contracts contract WHERE contract.id = promoted.contract_id "
        f"AND {main_owned_sql('contract')})) AND (promoted.id IN (SELECT resolution_run_id "
        f"FROM {PLAN} WHERE id = winner_id) OR promoted.id IN (SELECT run_id FROM "
        f"{REVISION_RUNS}) OR EXISTS (SELECT 1 FROM entity_resolution_candidates candidate "
        f"JOIN {PLAN} plan ON plan.id = candidate.decision_id AND plan.id = plan.winner_id "
        "WHERE candidate.run_id = promoted.id))",
    )
    # A promoted decision whose run stays behind would name a run Main cannot see.
    run(
        "decision_runs_cleared",
        "UPDATE entity_resolution_decisions decision SET resolution_run_id = NULL "
        f"FROM {PLAN} plan WHERE decision.id = plan.id AND plan.id = plan.winner_id "
        "AND decision.resolution_run_id IN (SELECT id FROM entity_resolution_runs "
        "WHERE project_branch_id = :branch)",
    )
    run(
        "candidates",
        "WITH staged AS (SELECT candidate.id, candidate.run_id, candidate.source_kind, "
        "COALESCE(source.logical_id, candidate.source_entity_id) AS source_entity_id, "
        "COALESCE(other.logical_id, candidate.candidate_entity_id) AS candidate_entity_id, "
        "plan.pair_key, run.contract_id, run.contract_version "
        f"FROM {PLAN} plan JOIN entity_resolution_candidates candidate "
        "ON candidate.decision_id = plan.id AND candidate.project_branch_id = :branch "
        f"JOIN entity_resolution_runs run ON run.id = candidate.run_id AND {main_owned_sql('run')} "
        + remap_join("source", "candidate.source_entity_id")
        + remap_join("other", "candidate.candidate_entity_id")
        + "WHERE plan.id = plan.winner_id), "
        "ranked AS (SELECT staged.*, row_number() OVER (PARTITION BY staged.run_id, "
        "staged.pair_key, staged.source_kind ORDER BY staged.id) AS rank FROM staged "
        "WHERE NOT EXISTS (SELECT 1 FROM entity_resolution_candidates twin WHERE "
        "twin.run_id = staged.run_id AND twin.pair_key = staged.pair_key AND "
        f"twin.source_kind = staged.source_kind AND {main_owned_sql('twin')})) "
        "UPDATE entity_resolution_candidates candidate SET project_branch_id = NULL, "
        "source_entity_id = ranked.source_entity_id, candidate_entity_id = "
        "ranked.candidate_entity_id, pair_key = ranked.pair_key, contract_id = "
        "ranked.contract_id, contract_version = ranked.contract_version "
        "FROM ranked WHERE candidate.id = ranked.id AND ranked.rank = 1",
    )
    run(
        "merge_history",
        "UPDATE entity_merge_history history SET project_branch_id = NULL, "
        f"keeper_entity_id = COALESCE((SELECT keeper.logical_id FROM {ENTITY_REMAP} keeper "
        "WHERE keeper.working_id = history.keeper_entity_id), history.keeper_entity_id) "
        f"FROM {PLAN} plan WHERE history.decision_id = plan.id AND plan.id = plan.winner_id "
        "AND history.project_branch_id = :branch",
    )
    return counts


def finish(session: Session, branch_id: uuid.UUID, done: StatementDone) -> dict[str, int]:
    """After the last batch: the effective-membership cache, which has no index on
    its decision column (one pass instead of one per batch), and merge history
    recorded without a decision, plus completed runs that prove coverage even
    when the branch produced no decisions."""

    counts: dict[str, int] = {}
    counts["runs"] = rowcount(
        session.execute(
            text(
                "UPDATE entity_resolution_runs run SET project_branch_id = NULL, "
                "contract_id = COALESCE(map.main_id, run.contract_id), contract_version = "
                "COALESCE(main_contract.version, run.contract_version) FROM entity_resolution_runs "
                f"promoted LEFT JOIN {CONTRACTS} map ON map.branch_id = promoted.contract_id "
                "LEFT JOIN entity_resolution_contracts main_contract "
                "ON main_contract.id = map.main_id "
                "WHERE run.id = promoted.id AND promoted.project_branch_id = :branch "
                "AND promoted.status = 'completed' AND (map.main_id IS NOT NULL OR EXISTS "
                "(SELECT 1 FROM entity_resolution_contracts contract "
                f"WHERE contract.id = promoted.contract_id AND {main_owned_sql('contract')}))"
            ),
            {"branch": branch_id},
        )
    )
    done("flip.resolution_history.runs", counts["runs"])
    table, column = EFFECTIVE_REFERENCE
    counts[f"repoint.{table}"] = rowcount(
        session.execute(
            text(
                f"UPDATE {table} ref SET {column} = losers.winner FROM {LOSERS} losers "
                f"WHERE ref.{column} = losers.loser"
            )
        )
    )
    done(f"flip.resolution_history.repoint.{table}", counts[f"repoint.{table}"])
    counts["merge_history_without_decision"] = rowcount(
        session.execute(
            text(
                "UPDATE entity_merge_history history SET project_branch_id = NULL, "
                "keeper_entity_id = COALESCE(keeper.logical_id, history.keeper_entity_id) "
                "FROM entity_merge_history target "
                + remap_join("keeper", "target.keeper_entity_id")
                + "WHERE history.id = target.id AND target.project_branch_id = :branch "
                "AND target.decision_id IS NULL AND (COALESCE(keeper.logical_id, "
                "target.keeper_entity_id) IS NULL OR NOT EXISTS (SELECT 1 FROM "
                + row_security_from(
                    "entities", "entity", "keeper.logical_id, target.keeper_entity_id"
                )
                + f" AND NOT {main_owned_sql('entity', table='entities')}))"
            ),
            {"branch": branch_id},
        )
    )
    done("flip.resolution_history.merge_history", counts["merge_history_without_decision"])
    return counts


def promote_resolution_history(
    session: Session,
    branch: ProjectBranch,
    done: StatementDone,
    *,
    residual_id: uuid.UUID | None = None,
    flip: bool = True,
    batch_size: int = BATCH_SIZE,
    after_batch: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, int]:
    """Every settled decision of the branch, batch by batch.

    ``after_batch`` gets each batch's counts and cursor; the repair commits (or
    rolls back, in a dry run) there. In the flip it is ``None``: the batches
    share the flip's transaction.
    """

    queued = prepare(session, branch, residual_id=residual_id, flip=flip, batch_size=batch_size)
    done("flip.resolution_history.queued", queued)
    totals: dict[str, int] = {"queued_decisions": queued}
    after: uuid.UUID | None = None
    while (cursor := plan_batch(session, after=after, limit=batch_size)) is not None:
        counts = promote_batch(session, branch.id, done)
        for name, value in counts.items():
            totals[name] = totals.get(name, 0) + value
        if after_batch is not None:
            after_batch({"after": after, "cursor": cursor, **counts})
        after = cursor
    counts = finish(session, branch.id, done)
    for name, value in counts.items():
        totals[name] = totals.get(name, 0) + value
    return totals


def decision_conflict_check(session: Session, branch: ProjectBranch) -> dict[str, Any]:
    """Readiness: a pair both Main and the branch settled, with different outcomes.

    The merge never overrules a decision Main settled, so such a pair would keep
    Main's outcome and silently drop the branch's review. Pairs are matched on
    the branch's ``pair_key`` as stored; a pair naming a working copy is caught
    by the flip, which keeps Main's decision and reports the conflict.
    """

    rows = session.execute(
        text(
            "SELECT branch_decision.pair_key, branch_decision.status, main.status AS main_status "
            "FROM entity_resolution_decisions branch_decision "
            "JOIN entity_resolution_decisions main ON main.project_id = branch_decision.project_id "
            "AND main.tenant_id IS NOT DISTINCT FROM branch_decision.tenant_id "
            f"AND ({governs_keyspace_sql('main', 'branch_decision.entity_type_name')} "
            f"OR {human_decision_sql('branch_decision')}) "
            f"AND main.pair_key = branch_decision.pair_key AND {main_owned_sql('main')} "
            "WHERE branch_decision.project_branch_id = :branch "
            "AND branch_decision.status = ANY(:settled) AND main.status = ANY(:settled) "
            "AND main.status <> branch_decision.status LIMIT 1000"
        ),
        {"branch": branch.id, "settled": list(SETTLED)},
    ).all()
    return check(
        "resolution_decision_conflicts",
        not rows,
        "No pair is settled differently on Main and on the branch"
        if not rows
        else (
            f"{len(rows)}{'+' if len(rows) == 1000 else ''} duplicate pair(s) were decided "
            "differently on Main and on this branch; re-decide them on the branch to agree "
            "with Main, or on Main, before merging"
        ),
        examples=[
            f"{row.pair_key}: branch {row.status}, Main {row.main_status}" for row in rows[:5]
        ],
        count=len(rows),
    )


__all__ = [
    "BATCH_SIZE",
    "DECISION_REFERENCES",
    "EFFECTIVE_REFERENCE",
    "PLAN",
    "SETTLED",
    "decision_conflict_check",
    "finish",
    "plan_batch",
    "prepare",
    "promote_batch",
    "promote_resolution_history",
]
