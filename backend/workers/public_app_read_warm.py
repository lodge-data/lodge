"""Worker that warms one hosted app's recently used reads for the viewers who made them."""

from __future__ import annotations

import logging
import uuid

import dramatiq

logger = logging.getLogger(__name__)

#: A run is bounded by ``viewer_read_warm.WARM_READS_PER_RUN`` reads, each by its budget.
TIME_LIMIT_MS = 10 * 60 * 1000
#: The scheduler's lease outlives the worker's limit so two runs never overlap.
LEASE_SECONDS = 11 * 60
#: While a publication was read this recently, each run queues the next one
#: ``FOLLOW_DELAY_MS`` later, so a read whose inputs changed is recomputed seconds
#: after the change instead of at the next minute tick. A run with nothing to do
#: only takes each read's version.
FOLLOW_SECONDS = 15 * 60
FOLLOW_DELAY_MS = 5_000


@dramatiq.actor(queue_name="maintenance", max_retries=0, time_limit=TIME_LIMIT_MS)
def warm_public_app_reads(publication_id: str) -> None:
    """Warm the publication's reads, release the lease its enqueuer took, and follow it."""

    from backend.api.public_apps.viewer_read_specs import read_within
    from backend.api.public_apps.viewer_read_warm import WARMED, lease_scope, warm_publication
    from backend.modules.ontology.read_cache import store

    publication = uuid.UUID(publication_id)
    try:
        outcomes = warm_publication(publication)
    finally:
        store.release_lease(lease_scope(publication))
    if outcomes[WARMED]:
        logger.info("Hosted-app read warm publication=%s outcomes=%s", publication_id, outcomes)
    if read_within(publication, seconds=FOLLOW_SECONDS):
        enqueue_warm(publication, delay_ms=FOLLOW_DELAY_MS)


def enqueue_warm(publication_id: uuid.UUID, *, delay_ms: int | None = None) -> bool:
    """Queue a warm of the publication unless one is already queued or running.

    Warming only saves viewers time, so a broker failure is logged and reported
    as not queued; it never fails the publish, the tick or the run that asked.
    """

    from backend.api.public_apps.viewer_read_warm import lease_scope
    from backend.config import settings
    from backend.modules.ontology.read_cache import store

    if not settings.read_cache_enabled:
        return False
    scope = lease_scope(publication_id)
    if not store.acquire_lease(scope, seconds=LEASE_SECONDS):
        return False
    try:
        warm_public_app_reads.send_with_options(args=(str(publication_id),), delay=delay_ms)
    except Exception:  # noqa: BLE001 - any broker failure leaves the cache cold, nothing else
        store.release_lease(scope)
        logger.warning(
            "Hosted-app read warm not queued publication=%s", publication_id, exc_info=True
        )
        return False
    return True


__all__ = ["enqueue_warm", "warm_public_app_reads"]
