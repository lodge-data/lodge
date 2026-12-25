"""Background refresh of the Main-only property facet cache.

Dispatched off the write path -- after a Main property-index run completes
(``backend.workers.tabular_property_index``) -- never from a request. Best
effort: a dispatch failure or a refresh failure never blocks the run that
triggered it; the cache simply stays at its previous (still individually
consistent) state until the next successful refresh.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from contextlib import contextmanager
from time import monotonic
from typing import Any, Iterator

import dramatiq
from sqlmodel import Session

logger = logging.getLogger(__name__)

# Bound each pass so facet refreshes share general worker capacity fairly.
PASS_SECONDS = 25.0
CONTINUATION_DELAY_MS = 20_000


class _PassExpired(Exception):
    pass


class _YieldingPacer:
    def __init__(self, inner: Any, deadline: float) -> None:
        self.inner = inner
        self.deadline = deadline
        self.expired = False

    def after_batch(self, ios: float, checkpoint: Callable[[], None]) -> None:
        if self.expired:
            raise _PassExpired

        def check() -> None:
            checkpoint()
            if monotonic() >= self.deadline:
                raise _PassExpired

        try:
            check()
            self.inner.after_batch(ios, check)
            check()
        except _PassExpired:
            # Let the current chunk be committed before yielding at the next
            # checkpoint, so even a pass under pressure makes progress.
            self.expired = True


def _continue_later(project_id: str) -> None:
    refresh_property_facet_summary_actor.send_with_options(
        args=(project_id,), delay=CONTINUATION_DELAY_MS
    )


@contextmanager
def _facet_session() -> Iterator[Session]:
    """Keep the session advisory lock on one connection across chunk commits."""
    import backend.workers.runtime as runtime

    with runtime.get_engine().connect() as connection:
        try:
            with Session(connection) as session:
                yield session
        except _PassExpired:
            raise
        except BaseException:
            # A failed unlock must not return a still-locked connection to the pool.
            connection.invalidate()
            raise


@dramatiq.actor(
    queue_name="ontology_facets", max_retries=2, time_limit=15 * 60 * 1000, notify_shutdown=True
)
def refresh_property_facet_summary_actor(project_id: str) -> None:
    """Recompute every cached facet row for one project's Main view.

    Idempotent: a retry (or a duplicate delivery) just recomputes and
    replaces the same rows. A run interrupted mid-refresh leaves the
    previous rows untouched (see
    ``facet_summary.refresh_project_facet_summary``), so a retry after
    Shutdown or a crash can never leave a mix of old and new values.
    """

    from backend.modules.ontology.property_values.facet_summary import (
        _default_pacer,
        refresh_project_facet_summary,
    )

    pacer = _YieldingPacer(_default_pacer(), monotonic() + PASS_SECONDS)
    try:
        with _facet_session() as session:
            report = refresh_project_facet_summary(session, uuid.UUID(project_id), pacer=pacer)
    except _PassExpired:
        # The refresh commits progress after each chunk. The chunk interrupted
        # during pacing is replayed from the last committed cursor.
        _continue_later(project_id)
        logger.info("property facet summary yielded project=%s", project_id)
        return
    if report.in_progress:
        _continue_later(project_id)
    if report.skipped_locked:
        logger.info("property facet summary refresh for project=%s already in flight", project_id)
        return
    logger.info(
        "property facet summary refreshed project=%s refreshed=%s in_progress=%s%s",
        project_id,
        report.refreshed,
        report.in_progress,
        f" ({', '.join(report.in_progress_properties)})" if report.in_progress_properties else "",
    )


def dispatch_property_facet_summary_refresh(*, project_id: uuid.UUID) -> None:
    """Best-effort enqueue; never raises into the caller's own run."""

    try:
        refresh_property_facet_summary_actor.send(str(project_id))
    except Exception:
        logger.exception(
            "failed to dispatch property facet summary refresh for project=%s", project_id
        )


__all__ = [
    "dispatch_property_facet_summary_refresh",
    "refresh_property_facet_summary_actor",
]
