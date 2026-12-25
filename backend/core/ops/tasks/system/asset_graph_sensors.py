"""Scheduled sensor → asset-runtime dispatcher.

Bridges a gap in the sensor registry: sensors declare which
DomainEvent verbs trigger which assets, but until this task runs, no
materializations actually fire from real events. Each tick:

1. Read distinct verbs from recent events (1h lookback)
2. ``sensors_triggered_by(verbs)`` → set of target keys
3. Build a graph over registered assets, plan = topo-sorted
   triggered subset, dispatch via ``run_plan``

Empty registry tolerance: until the first @assets are actually
defined, the dispatcher logs and exits cleanly. The scheduled task
lands harmlessly on every tick.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import and_, or_
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.branch_visibility import not_main_owned_clause
from backend.core.ops.audit_log import record_event
from backend.models.assets.graph_executions import (
    AssetGraphExecution,
    AssetGraphExecutionStatus,
)
from backend.models.project_branches import ProjectBranch
from backend.modules.asset_graph import (
    dispatch_sensor_triggered_assets,
)
from backend.modules.asset_graph.dispatch.retry import drain_retry_queue
from backend.modules.asset_graph.dispatch.status import ONTOLOGY_RETRY_STALE_RUNNING_TIMEOUT
from backend.modules.asset_graph.runtime.runner import MaterializationRunResult

logger = logging.getLogger(__name__)


def run_scheduled_asset_graph_sensors(session: Session) -> None:
    result = dispatch_sensor_triggered_assets(session)
    branch_retry_runs = _drain_due_branch_retries(session)
    triggered = len(result.triggered_keys)
    dropped = len(result.unregistered_dropped)
    succeeded = (result.run.succeeded if result.run else 0) + sum(
        run.succeeded for run in branch_retry_runs
    )
    failed = (result.run.failed if result.run else 0) + sum(run.failed for run in branch_retry_runs)
    skipped = (result.run.skipped if result.run else 0) + sum(
        run.skipped for run in branch_retry_runs
    )
    logger.info(
        "Scheduled asset-graph sensors: scanned=%d verbs=%d "
        "triggered=%d unregistered_dropped=%d "
        "ran(succeeded=%d failed=%d skipped=%d)",
        result.events_scanned,
        result.distinct_verbs,
        triggered,
        dropped,
        succeeded,
        failed,
        skipped,
    )
    # Audit only when something actually ran. A quiet tick over an
    # empty registry shouldn't spam the audit log every 2 minutes.
    if succeeded > 0 or failed > 0:
        record_event(
            session=session,
            event_type="asset_graph.sensors.dispatched",
            actor=None,
            actor_email="scheduler",
            details={
                "events_scanned": result.events_scanned,
                "distinct_verbs": result.distinct_verbs,
                "triggered_keys": sorted(result.triggered_keys),
                "succeeded": succeeded,
                "failed": failed,
                "skipped": skipped,
                "branch_retry_runs": len(branch_retry_runs),
            },
        )


def _drain_due_branch_retries(session: Session) -> list[MaterializationRunResult]:
    """Drain overdue persisted work without firing branch schedules or sensors."""

    now = datetime.now(timezone.utc)
    candidate_branch_ids = session.exec(
        select(AssetGraphExecution.project_branch_id)
        .join(
            ProjectBranch,
            col(ProjectBranch.id) == col(AssetGraphExecution.project_branch_id),
        )
        .where(not_main_owned_clause(AssetGraphExecution))
        .where(col(ProjectBranch.status) == "active")
        .where(col(ProjectBranch.archived_at).is_(None))
        .where(
            or_(
                and_(
                    col(AssetGraphExecution.status) == AssetGraphExecutionStatus.QUEUED,
                    col(AssetGraphExecution.next_attempt_at) <= now,
                ),
                and_(
                    col(AssetGraphExecution.status) == AssetGraphExecutionStatus.RUNNING,
                    or_(
                        col(AssetGraphExecution.last_started_at).is_(None),
                        col(AssetGraphExecution.last_started_at)
                        <= now - ONTOLOGY_RETRY_STALE_RUNNING_TIMEOUT,
                    ),
                ),
            )
        )
        .distinct()
        .execution_options(include_all_project_branches=True)
    ).all()
    runs = []
    for branch_id in candidate_branch_ids:
        if branch_id is None:
            continue
        with selected_branch_scope(branch_id):
            runs.extend(drain_retry_queue(session, now=now))
    return runs
