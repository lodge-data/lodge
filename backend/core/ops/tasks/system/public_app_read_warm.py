"""Hand each recently used hosted app to a worker that warms its viewers' reads."""

from __future__ import annotations

from sqlmodel import Session


def run_scheduled_public_app_read_warm(session: Session) -> int:
    """Queue one warm per hosted app read within the refresh window; apps queued.

    The tick only discovers and enqueues. The worker decides what is stale,
    whether the host can afford it, and recomputes as each recorded viewer.
    A lease per publication keeps one warm in flight.
    """

    # Imported here: the periodic registry is built while workers boot, before
    # the API modules these need are importable.
    from backend.api.public_apps.viewer_read_specs import recent_publications
    from backend.config import settings
    from backend.workers.public_app_read_warm import enqueue_warm

    del session  # The worker opens its own sessions under each viewer's scope.
    if not settings.read_cache_enabled:
        return 0
    publications = recent_publications(within_seconds=settings.read_cache_refresh_recent_seconds)
    return sum(1 for publication in publications if enqueue_warm(publication))


__all__ = ["run_scheduled_public_app_read_warm"]
