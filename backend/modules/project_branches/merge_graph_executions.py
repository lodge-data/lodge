"""Promoted documents bring the branch's extraction runs to Main.

Main decides which documents still need entity extraction from their
succeeded ``entities`` executions (``extraction_batch.scope``: ``never_run``
and ``stale``; ``_is_fresh_succeeded`` on a batch resume). The extraction's
output merges with the branch, so without its execution a promoted document
the branch extracted counts as never run on Main and is extracted again.

For every document the merge promotes, the branch's succeeded execution of it
(``asset_key`` ``entities``, partitioned by the id the branch saw: the working
copy's for a copy-on-write edit) becomes Main's, keyed as Main keys it: the
Main document id in ``partition_key`` and ``main`` in ``dedupe_key``
(``execution_dedupe_key``). Where Main already has an execution of the
document:

- a queued or running one keeps the key; it is live queue work and runs on
  the merged content anyway;
- otherwise Main's row takes the branch's run state in place (its id is kept,
  since pipeline runs name executions by id). The branch ran the content Main
  now has, so its run replaces Main's older or failed one.

Promoting a copy-on-write document stamps its Main row's ``updated_at`` with
the merge time, which would make the carried run look stale. A run that was
current on the branch (finished at or after the working copy's last edit) is
therefore carried as current on Main: its ``last_finished_at`` moves up to the
Main row's ``updated_at``, and ``telemetry`` keeps the branch's own finish
time. A run older than the branch's last edit is carried unchanged and stays
stale.

Executions that did not succeed and those of documents the merge does not
promote stay with the branch. The work is three set-based statements per
merge (lock the Main keys the dispatcher locks, adopt, relabel), bounded by
the promoted documents.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import main_owned_sql
from backend.models.assets.graph_executions import AssetGraphExecutionStatus
from backend.modules.project_branches.merge_entries import BranchCommitEntryView
from backend.modules.project_branches.merge_layered_plan import uuid_array
from backend.modules.project_branches.merge_layered_progress import rowcount

#: Executions of the per-document extraction, the one a merge carries.
EXTRACTION_ASSET = "entities"

_PLAN = f"""
    SELECT branch_run.id AS branch_run_id, main_run.id AS main_run_id,
           plan.logical_id::text AS partition_key, main_key.dedupe_key,
           CASE WHEN branch_run.last_finished_at >= working.updated_at
                THEN greatest(branch_run.last_finished_at, logical.updated_at)
                ELSE branch_run.last_finished_at END AS finished_at
    FROM unnest(CAST(:working AS uuid[]), CAST(:logical AS uuid[]))
         AS plan(working_id, logical_id)
    JOIN asset_graph_executions branch_run
      ON branch_run.project_branch_id = :branch
     AND branch_run.asset_key = '{EXTRACTION_ASSET}'
     AND branch_run.partition_key = plan.working_id::text
     AND branch_run.status = :succeeded
    JOIN documents working ON working.id = plan.working_id
    JOIN documents logical ON logical.id = plan.logical_id
    CROSS JOIN LATERAL (
        -- execution_dedupe_key's Main form, with the branch run's tenant segment.
        SELECT split_part(branch_run.dedupe_key, chr(31), 1) || chr(31) || 'main'
               || chr(31) || branch_run.asset_key || chr(31) || plan.logical_id::text
               AS dedupe_key
    ) main_key
    LEFT JOIN asset_graph_executions main_run
      ON {main_owned_sql("main_run", table="asset_graph_executions")}
     AND main_run.dedupe_key = main_key.dedupe_key
"""

#: The branch's own finish time, kept when ``finished_at`` moves it forward.
_CARRIED_TELEMETRY = (
    "branch_run.telemetry || jsonb_build_object('merged_from_branch', CAST(:branch AS text), "
    "'branch_finished_at', branch_run.last_finished_at)"
)

_LOCK = f"""
    WITH plan AS ({_PLAN})
    SELECT pg_advisory_xact_lock(hashtextextended(dedupe_key, 0))
    FROM (SELECT DISTINCT dedupe_key FROM plan ORDER BY dedupe_key) AS keys
"""

_ADOPT = f"""
    WITH plan AS ({_PLAN})
    UPDATE asset_graph_executions main_run SET
        status = branch_run.status, attempts = branch_run.attempts,
        max_attempts = branch_run.max_attempts, source = branch_run.source,
        last_error = NULL, last_started_at = branch_run.last_started_at,
        last_finished_at = plan.finished_at,
        last_trigger_event_at = branch_run.last_trigger_event_at,
        pending_trigger_event_at = NULL, next_attempt_at = branch_run.next_attempt_at,
        dead_lettered_at = NULL, cancel_requested_at = NULL, stage = branch_run.stage,
        active_stage_started_at = NULL, active_stage_heartbeat_at = NULL,
        rows_processed = branch_run.rows_processed, rows_total = branch_run.rows_total,
        telemetry = {_CARRIED_TELEMETRY}, updated_at = now()
    FROM plan JOIN asset_graph_executions branch_run ON branch_run.id = plan.branch_run_id
    WHERE main_run.id = plan.main_run_id AND main_run.status NOT IN (:queued, :running)
"""

_RELABEL = f"""
    WITH plan AS ({_PLAN})
    UPDATE asset_graph_executions branch_run SET project_branch_id = NULL,
        partition_key = plan.partition_key, dedupe_key = plan.dedupe_key,
        last_finished_at = plan.finished_at, telemetry = {_CARRIED_TELEMETRY}
    FROM plan WHERE branch_run.id = plan.branch_run_id AND plan.main_run_id IS NULL
"""


def promoted_documents(changes: Iterable[BranchCommitEntryView]) -> dict[uuid.UUID, uuid.UUID]:
    """Working id -> Main id of every document the flip promotes."""

    return {
        change.resource_id: change.logical_resource_id
        for change in changes
        if change.resource_kind == "document" and change.change_type != "deleted"
    }


def promote_extraction_runs(
    session: Session, *, branch_id: uuid.UUID, documents: dict[uuid.UUID, uuid.UUID]
) -> dict[str, int]:
    """Carry the branch's succeeded extractions of ``documents`` to Main."""

    counts = {"extraction_runs": 0, "extraction_runs.adopted": 0}
    if not documents:
        return counts
    working = list(documents)
    params = {
        "working": working,
        "logical": [documents[working_id] for working_id in working],
        "branch": branch_id,
        "succeeded": AssetGraphExecutionStatus.SUCCEEDED,
        "queued": AssetGraphExecutionStatus.QUEUED,
        "running": AssetGraphExecutionStatus.RUNNING,
    }
    arrays = (uuid_array("working"), uuid_array("logical"))
    # The dispatcher serializes every lookup of a key on this lock; without it
    # a Main enqueue of a promoted document could insert the key between the
    # plan and the relabel.
    session.execute(text(_LOCK).bindparams(*arrays), params)
    counts["extraction_runs.adopted"] = rowcount(
        session.execute(text(_ADOPT).bindparams(*arrays), params)
    )
    counts["extraction_runs"] = rowcount(
        session.execute(text(_RELABEL).bindparams(*arrays), params)
    )
    return counts


__all__ = ["EXTRACTION_ASSET", "promote_extraction_runs", "promoted_documents"]
