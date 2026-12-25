"""Asynchronous workers for generic ontology summary projections."""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime
from typing import Any

import dramatiq
import redis
from sqlalchemy.exc import OperationalError

import backend.workers.runtime as _runtime
from backend.config import settings
from backend.core.jobs import work_priority
from backend.core.runtime.fair_turns import INTERACTIVE
from backend.modules.ontology.timeseries.cohort import InvalidCohortShape
from backend.modules.ontology.timeseries.summary_projection import (
    _client,
    _queue_key,
    forget_summary_shape,
    note_refresh_failure,
    note_refresh_success,
    refresh_summary_shape,
)
from backend.modules.ontology.timeseries.summary_refresh_queue import promotion_key
from backend.modules.ontology.timeseries.summary_refresh_slots import acquire_refresh_slot
from backend.modules.ontology.timeseries.summary_subset_index import LAST_READ_INDEX
from backend.modules.ontology.timeseries.summary_worker_lease import SummaryWorkerLease

logger = logging.getLogger(__name__)

# Check the last read and relinquish all owned queue markers in one Redis
# operation. A concurrent read either makes this delivery active before the
# check, or can enqueue a replacement after the markers are removed.
_RELEASE_IDLE = """
if redis.call('get', KEYS[1]) ~= ARGV[1] then return 0 end
local last_read = redis.call('zscore', KEYS[4], ARGV[2])
if not last_read or tonumber(last_read) >= tonumber(ARGV[3]) then return 0 end
local queued = redis.call('get', KEYS[2])
if redis.call('exists', KEYS[3]) == 1 or (queued and string.sub(queued, 1, 2) == 'i:') then
  return 0
end
redis.call('del', KEYS[1], KEYS[2], KEYS[3])
return 1
"""


def _release_idle_delivery(lease: SummaryWorkerLease, shape_id: str) -> bool:
    if (
        work_priority.message_priority(
            {work_priority.OPTION: work_priority.current_interactive_until()}
        )
        == INTERACTIVE
    ):
        return False
    try:
        return bool(
            lease.client.eval(
                _RELEASE_IDLE,
                4,
                *lease.keys,
                LAST_READ_INDEX,
                lease.token,
                shape_id,
                str(time.time() - settings.ontology_summary_warm_idle_days * 86_400),
            )
        )
    except (OSError, redis.RedisError):
        logger.warning("Summary warmup activity unavailable; keeping delivery", exc_info=True)
        return False


def _retry_database_failure(retries: int, exc: BaseException) -> bool:
    return retries < 2 and isinstance(exc, OperationalError)


# A lost database connection usually means the server is restarting or under
# memory pressure. Retrying within seconds re-runs the same heavy aggregation
# while it recovers, so retries wait 30-60 s and then 60-120 s (jittered).
@dramatiq.actor(
    queue_name="ontology_summary",
    max_retries=2,
    retry_when=_retry_database_failure,
    min_backoff=30_000,
    max_backoff=120_000,
    time_limit=3_600_000,
    notify_shutdown=True,
)
def refresh_summary_projection(
    descriptor: dict[str, Any], project_branch_id: str | None = None
) -> None:
    """Refresh one registered shape off the request and canonical-write paths."""

    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.core.project_branches.runtime import resolve_project_branch_argument

    branch_id = resolve_project_branch_argument(project_branch_id)
    shape_id = descriptor.get("_shape_id")
    if not isinstance(shape_id, str) or not shape_id:
        raise ValueError("summary refresh needs a shape id")
    queue_key = _queue_key(shape_id)
    lease = SummaryWorkerLease(
        _client(), f"{queue_key}:owner", companion_keys=(queue_key, promotion_key(shape_id))
    )
    if not lease.acquire():
        return
    with selected_branch_scope(branch_id):
        try:
            if _release_idle_delivery(lease, shape_id):
                return
            slot = acquire_refresh_slot(_client())
            if slot is None:
                # Every fleet-wide slot is busy. Releasing the delivery clears
                # the queue marker; the shape is still unverified at the current
                # revision, so the next sweep queues it again. Nothing failed.
                logger.info("Summary refresh of shape %s deferred: all slots busy", shape_id)
                return
            try:
                _refresh_with_session(descriptor, branch_id, lease)
            finally:
                slot.release()
        except Exception:
            backoff = note_refresh_failure(descriptor)
            if backoff is None or backoff[0] == 1:
                logger.exception("Ontology summary projection refresh failed")
            else:
                logger.warning(
                    "Ontology summary projection refresh of shape %s failed %d times; "
                    "next scheduled retry at %s",
                    descriptor.get("_shape_id"),
                    backoff[0],
                    datetime.fromtimestamp(backoff[1], UTC).isoformat(),
                )
            raise
        finally:
            lease.release()


def _refresh_with_session(
    descriptor: dict[str, Any], branch_id: Any, lease: SummaryWorkerLease
) -> None:
    from backend.core.project_branches.runtime import project_branch_is_active

    with _runtime.get_session() as session:
        if branch_id is not None and not project_branch_is_active(session, branch_id):
            # The branch was merged, discarded or archived after this
            # refresh was queued. Nothing can read the shape any more.
            forget_summary_shape(descriptor, session)
            return
        try:
            refresh_summary_shape(session, descriptor, can_publish=lease.owned)
        except InvalidCohortShape as exc:
            # The shape can never be built, so retrying it only repeats
            # this failure. Retire it; a corrected read registers a new one.
            if not forget_summary_shape(descriptor, session):
                # Not retired (already logged): back it off instead of
                # letting every sweep queue it again.
                note_refresh_failure(descriptor)
                return
            logger.warning(
                "Retired invalid summary shape %s of project %s: %s",
                descriptor.get("_shape_id"),
                descriptor.get("project_id"),
                exc,
            )
            return
        note_refresh_success(descriptor)


__all__ = ["refresh_summary_projection"]
