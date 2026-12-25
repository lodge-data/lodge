"""Retry queue draining for asset graph dispatch."""

from __future__ import annotations

import logging
import uuid
from contextlib import AbstractContextManager, nullcontext
from datetime import datetime
from typing import Optional

from sqlmodel import Session

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ops.drain_lease import hold_drain_lease
from backend.models.assets.graph_executions import AssetGraphExecution, AssetGraphExecutionStatus
from backend.modules.asset_graph.dispatch.drain_after_commit import (
    schedule_asset_graph_drain_after_commit,
)
from backend.modules.asset_graph.dispatch.fair_pick import owes_turn
from backend.modules.asset_graph.dispatch.handoff import assets_resumable, handoff_on_shutdown
from backend.modules.asset_graph.dispatch.pending import promote_pending_trigger
from backend.modules.asset_graph.dispatch.single import dispatch_single_asset
from backend.modules.asset_graph.dispatch.status import (
    DEFAULT_RETRY_LIMIT,
    RETRY_BACKOFF,
    claim_planned_row,
    due_retry_rows,
    next_retry_rows,
    retry_include_upstream,
    run_post_execution_ontology_audits,
    utcnow,
)
from backend.modules.asset_graph.runtime.runner import MaterializationRunResult, RunStatus

logger = logging.getLogger(__name__)


def dispatch_post_commit_materializations(session: Session) -> None:
    """Offer every durable child run recorded by the asset transaction."""

    from backend.modules.ontology.projection.async_runs import (
        POST_COMMIT_MATERIALIZATION_DISPATCHES,
    )
    from backend.modules.ontology.projection.materialization_run_kind import (
        dispatch_materialization_run,
    )
    from backend.modules.ontology.tabular_mapping.property_index_recovery import (
        POST_COMMIT_PROPERTY_INDEX_DISPATCHES,
        dispatch_recovered_property_indexes,
    )

    dispatch_recovered_property_indexes(
        session.info.pop(POST_COMMIT_PROPERTY_INDEX_DISPATCHES, set())
    )
    pending = session.info.pop(POST_COMMIT_MATERIALIZATION_DISPATCHES, set())
    for run_id, project_branch_id in sorted(pending, key=lambda item: str(item[0])):
        try:
            dispatch_materialization_run(
                run_id=run_id,
                project_branch_id=project_branch_id,
            )
        except Exception:  # noqa: BLE001 - the durable sweeper re-offers queued runs
            logger.exception(
                "automatic materialization %s broker offer failed; recovery will re-dispatch",
                run_id,
            )


def _deploy_wait_for(
    row: AssetGraphExecution, *, resumable: bool
) -> AbstractContextManager[str | None]:
    """Hold a drain lease while a full run executes, so a deploy waits for it
    rather than rolling the worker underneath (a projection rebuild was
    restarted by the fleet roll on every merge, eight attempts in one day).

    The per-document ontology leaf runs are seconds long and arrive with
    every upload; leasing those would keep the gate busy without protecting
    anything worth the deploy delay, so they run without one.
    """
    if not retry_include_upstream(row):
        return nullcontext()
    label = f"asset={row.asset_key} execution={row.id}"
    if row.partition_key:
        label += f" partition={row.partition_key}"
    # A resumable execution hands itself back at shutdown (handoff.py), so the
    # deployer may restart through it once its resumable ceiling passes.
    return hold_drain_lease("asset-graph", label=label, resumable=resumable)


def drain_retry_queue(
    session: Session,
    *,
    now: datetime,
    limit: int = DEFAULT_RETRY_LIMIT,
) -> list[MaterializationRunResult]:
    """Run due retry rows and transition persistent queue state.

    The pass is planned once, then each row is claimed only when its turn
    comes: locked, checked still due, marked RUNNING and stamped with the
    moment it starts. Claiming the whole plan up front held its row locks only
    until the first row's commit, so a second drain could take and run the
    same rows, and stamped every row with the pass's start time, so a row that
    waited behind the rows ahead of it reported that wait as its build time.
    A row another drain claimed, or that was cancelled or rescheduled while it
    waited, is skipped.
    """
    retry_runs: list[MaterializationRunResult] = []
    planned_ids = [row.id for row in next_retry_rows(session, now=now, limit=limit)]
    # Release the plan's row locks: a concurrent drain plans around a locked
    # row, and each row is locked again when it is claimed.
    session.commit()
    for index, planned_id in enumerate(planned_ids):
        if index and _turn_owed_elsewhere(session, planned_id):
            # Give the slot up between rows; the rest of the pass is still
            # queued and the next drain takes it in its fair turn.
            schedule_asset_graph_drain_after_commit(session)
            session.commit()
            break
        claimed_at = max(now, utcnow())
        row = claim_planned_row(session, planned_id, now=claimed_at)
        if row is None:
            continue
        row.status = AssetGraphExecutionStatus.RUNNING
        row.attempts += 1
        row.last_started_at = claimed_at
        row.last_finished_at = None
        # This run covers every trigger committed before its RUNNING
        # transition. A later trigger blocks on this row transition, observes
        # RUNNING, and writes a fresh marker for closeout to promote.
        row.pending_trigger_event_at = None
        row.last_error = None
        row.cancel_requested_at = None
        row.stage = None
        row.active_stage_started_at = None
        row.active_stage_heartbeat_at = None
        row.rows_processed = 0
        row.rows_total = 0
        row.telemetry = {}
        session.add(row)
        session.commit()
        resumable = assets_resumable(row.asset_key, include_upstream=retry_include_upstream(row))
        try:
            # Deploys wait for the run rather than rolling the worker under
            # it: a projection rebuild with no lease was restarted by the
            # fleet roll on every merge (eight attempts in one day).
            with (
                tenant_scope(row.tenant_id),
                _deploy_wait_for(row, resumable=resumable),
                handoff_on_shutdown(session, row, resumable=resumable),
            ):
                run = dispatch_single_asset(
                    session,
                    row.asset_key,
                    partition_key=row.partition_key,
                    now=claimed_at,
                    include_upstream=retry_include_upstream(row),
                    metadata={
                        "asset_graph_execution_id": str(row.id),
                        "asset_graph_execution_source": row.source,
                    },
                )
        except Exception as exc:  # noqa: BLE001 - retry state must survive unexpected failures
            finished_at = utcnow()
            session.rollback()
            _discard_post_commit_materializations(session)
            retry_row = session.get(type(row), row.id)
            if retry_row is None:
                continue
            if retry_row.status == AssetGraphExecutionStatus.CANCELLED:
                retry_row.last_finished_at = finished_at
                session.add(retry_row)
                session.commit()
                continue
            retry_row.last_error = str(exc)[:500]
            retry_row.last_finished_at = finished_at
            if retry_row.attempts >= retry_row.max_attempts:
                retry_row.status = AssetGraphExecutionStatus.DEAD_LETTER
                retry_row.dead_lettered_at = finished_at
            else:
                retry_row.status = AssetGraphExecutionStatus.QUEUED
                retry_row.next_attempt_at = finished_at + RETRY_BACKOFF
            session.add(retry_row)
            session.commit()
            continue

        retry_runs.append(run)
        finished_at = utcnow()
        failed = next((item for item in run.per_asset if item.status == RunStatus.FAILED), None)
        if failed is not None:
            # A materialization failure captured in per_asset (not raised)
            # can leave the shared session in an aborted transaction (e.g.
            # UndefinedTable -> InFailedSqlTransaction). Clear it before the
            # queue-state write, or that write itself fails, the drain dies
            # mid-pass, and the row is stranded — poisoning every later
            # drain run on the same poisoned row.
            session.rollback()
        retry_row = session.get(type(row), row.id)
        if retry_row is None:
            _discard_post_commit_materializations(session)
            continue
        retry_row.last_finished_at = finished_at
        if retry_row.status == AssetGraphExecutionStatus.CANCELLED:
            session.add(retry_row)
            session.commit()
            _discard_post_commit_materializations(session)
            continue
        cancelled = next(
            (item for item in run.per_asset if item.status == RunStatus.CANCELLED),
            None,
        )
        if cancelled is not None:
            retry_row.status = AssetGraphExecutionStatus.CANCELLED
            retry_row.last_error = cancelled.error
            session.add(retry_row)
            session.commit()
            _discard_post_commit_materializations(session)
            continue
        if failed is None:
            retry_row.status = AssetGraphExecutionStatus.SUCCEEDED
            retry_row.last_error = None
            retry_row.dead_lettered_at = None
            partition_map = (
                {item.key: retry_row.partition_key for item in run.per_asset}
                if retry_row.partition_key is not None
                else None
            )
            run_post_execution_ontology_audits(
                session,
                run=run,
                partition_keys=partition_map,
                tenant_id=retry_row.tenant_id,
            )
            promote_pending_trigger(session, row=retry_row, now=finished_at)
        else:
            retry_row.last_error = failed.error
            if retry_row.attempts >= retry_row.max_attempts:
                retry_row.status = AssetGraphExecutionStatus.DEAD_LETTER
                retry_row.dead_lettered_at = finished_at
            else:
                retry_row.status = AssetGraphExecutionStatus.QUEUED
                retry_row.next_attempt_at = finished_at + RETRY_BACKOFF
        session.add(retry_row)
        session.commit()
        if failed is None:
            dispatch_post_commit_materializations(session)
        else:
            _discard_post_commit_materializations(session)
    return retry_runs


def _turn_owed_elsewhere(session: Session, row_id: uuid.UUID) -> bool:
    row = session.get(AssetGraphExecution, row_id, populate_existing=True)
    if row is None or row.status != AssetGraphExecutionStatus.QUEUED:
        return False
    holder = due_retry_rows(
        session, now=utcnow(), limit=1, exclude_ids=set(), priority=None, lock=False
    )
    return bool(holder) and owes_turn(session, holder=holder[0], row=row)


def _discard_post_commit_materializations(session: Session) -> None:
    from backend.modules.ontology.projection.async_runs import (
        POST_COMMIT_MATERIALIZATION_DISPATCHES,
    )
    from backend.modules.ontology.tabular_mapping.property_index_recovery import (
        POST_COMMIT_PROPERTY_INDEX_DISPATCHES,
    )

    session.info.pop(POST_COMMIT_PROPERTY_INDEX_DISPATCHES, None)
    session.info.pop(POST_COMMIT_MATERIALIZATION_DISPATCHES, None)


def merge_run_results(runs: list[MaterializationRunResult]) -> Optional[MaterializationRunResult]:
    if not runs:
        return None
    per_asset = tuple(row for run in runs for row in run.per_asset)
    results: dict[str, object] = {}
    for run in runs:
        results.update(run.results)
    return MaterializationRunResult(per_asset=per_asset, results=results)
