"""Redis cancel-flag helpers for ingestion jobs and managed pipeline runs.

The flag is the single source of truth for "operator wants this work
to stop". Setting it is the API's job; observing it is the worker's
job. The flag is namespaced separately from the existing
``lodge:cancel:{run_id}`` keys used by the legacy pipeline runner so
the three systems can't collide:

- ``lodge:job_cancel:{job_id}`` — ingestion jobs (this file's original use)
- ``lodge:pipeline_run_cancel:{run_id}`` — managed-pipeline runs (added
  for the streaming Pipelines UX so a Cancel button can interrupt a run
  between nodes without racing the DB write of the next node's status)

24h TTL is intentional: work that runs longer than 24h is itself a
defect that should be diagnosed separately. The flag living indefinitely
would let a stale cancel from yesterday silently kill a fresh run that
happens to recycle the same UUID (which never happens with UUIDs, but
defensively bounding the lifetime is still cheap insurance).
"""

import logging
import uuid
from typing import Any, cast

from backend.core.clients.redis import get_redis

logger = logging.getLogger(__name__)

CANCEL_FLAG_TTL_SECONDS = 86_400  # 24h


def _flag_key(job_id: uuid.UUID) -> str:
    return f"lodge:job_cancel:{job_id}"


def _run_flag_key(run_id: uuid.UUID) -> str:
    return f"lodge:pipeline_run_cancel:{run_id}"


def set_cancel_flag(job_id: uuid.UUID) -> None:
    """Mark a job as cancellation-requested.

    Redis failures are logged but not raised: the DB state transition
    is the source of truth, and the flag is an optimisation that lets
    a live worker exit promptly. If Redis is down we accept a slower
    cancel (worker only stops on its next stream-boundary state read).
    """
    try:
        get_redis().setex(_flag_key(job_id), CANCEL_FLAG_TTL_SECONDS, "1")
    except Exception:
        logger.exception("Failed to set cancel flag for job %s", job_id)


def clear_cancel_flag(job_id: uuid.UUID) -> None:
    """Clear a job's cancel flag.

    Called when resuming a cancelled job by dispatching a fresh one — the
    new job has a different UUID so this is really for hygiene; the old
    flag would simply expire on its own.
    """
    try:
        get_redis().delete(_flag_key(job_id))
    except Exception:
        logger.exception("Failed to clear cancel flag for job %s", job_id)


def is_cancel_requested(job_id: uuid.UUID) -> bool:
    """Cheap read of the cancel flag. Returns False on Redis errors.

    Workers call this between work units. The fail-open behaviour
    (Redis error → return False) means a Redis outage doesn't spuriously
    cancel running syncs.
    """
    try:
        return get_redis().get(_flag_key(job_id)) is not None
    except Exception:
        logger.exception("Failed to read cancel flag for job %s", job_id)
        return False


def set_run_cancel_flag(run_id: uuid.UUID) -> None:
    """Mark a managed-pipeline run as cancellation-requested.

    Sibling of ``set_cancel_flag`` for ``ManagedPipelineRun``. The
    execution engine checks this between node dispatches in
    ``advance_pipeline_run``; for an in-flight connector_sync node we
    additionally set the underlying job's cancel flag so the live
    ``StreamReader`` exits at its next file boundary.
    """
    try:
        get_redis().setex(_run_flag_key(run_id), CANCEL_FLAG_TTL_SECONDS, "1")
    except Exception:
        logger.exception("Failed to set cancel flag for pipeline run %s", run_id)


def clear_run_cancel_flag(run_id: uuid.UUID) -> None:
    """Clear a run's cancel flag. Hygiene only — TTL would do the same."""
    try:
        get_redis().delete(_run_flag_key(run_id))
    except Exception:
        logger.exception("Failed to clear cancel flag for pipeline run %s", run_id)


def runs_with_cancel_requested(run_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """The runs among ``run_ids`` whose cancel flag is set, read in one round trip. Fail-open."""
    if not run_ids:
        return set()
    try:
        flags = cast(list[Any], get_redis().mget([_run_flag_key(run_id) for run_id in run_ids]))
    except Exception:
        logger.exception("Failed to read cancel flags for %d pipeline runs", len(run_ids))
        return set()
    return {run_id for run_id, flag in zip(run_ids, flags) if flag is not None}


def is_run_cancel_requested(run_id: uuid.UUID) -> bool:
    """Cheap read of the pipeline-run cancel flag. Fail-open on Redis errors."""
    try:
        return get_redis().get(_run_flag_key(run_id)) is not None
    except Exception:
        logger.exception("Failed to read cancel flag for pipeline run %s", run_id)
        return False
