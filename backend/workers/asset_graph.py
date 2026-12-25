"""Dramatiq actors for persisted asset-graph execution rows."""

from __future__ import annotations

import logging
from datetime import datetime, timezone

import dramatiq

import backend.modules.asset_graph.assets  # noqa: F401
import backend.modules.asset_graph.sensors.concrete  # noqa: F401
import backend.workers.runtime as _runtime
from backend.core.runtime import delivery_outcome
from backend.modules.asset_graph.dispatch.retry import drain_retry_queue
from backend.modules.asset_graph.dispatch.status import DEFAULT_RETRY_LIMIT

logger = logging.getLogger(__name__)


@dramatiq.actor(queue_name="asset_graph", max_retries=0, time_limit=3_600_000)
def drain_asset_graph_queue(
    limit: int = DEFAULT_RETRY_LIMIT,
    project_branch_id: str | None = None,
) -> None:
    """Drain due asset-graph work without waiting for the scheduler tick."""

    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.core.project_branches.runtime import resolve_project_branch_argument

    started_at = datetime.now(timezone.utc)
    with selected_branch_scope(resolve_project_branch_argument(project_branch_id)):
        with _runtime.get_session() as session:
            runs = drain_retry_queue(session, now=started_at, limit=limit)
    if not runs:
        delivery_outcome.record_refused()
        return
    delivery_outcome.record_claimed()
    logger.info("Drained %d asset-graph execution run(s)", len(runs))


def enqueue_asset_graph_drain(
    *,
    limit: int = DEFAULT_RETRY_LIMIT,
    project_branch_id: str | None = None,
    delay_ms: int = 0,
) -> None:
    from backend.core.ontology.branch_scope import current_project_branch_id
    from backend.core.project_branches.runtime import parse_project_branch_argument

    selected_id = current_project_branch_id()
    requested_id = parse_project_branch_argument(project_branch_id)
    if delay_ms < 0:
        raise ValueError("Asset-graph drain delay must not be negative")
    if project_branch_id is not None and requested_id != selected_id:
        raise ValueError("asset graph drain must be enqueued from its selected branch")
    target_id = str(selected_id) if selected_id is not None else None
    if delay_ms:
        drain_asset_graph_queue.send_with_options(args=(limit, target_id), delay=delay_ms)
    else:
        drain_asset_graph_queue.send(limit, target_id)
