"""Dramatiq actor that applies queued access governance work with system access."""

from __future__ import annotations

import logging
import uuid
from typing import Any

import dramatiq

import backend.workers.runtime as _runtime

logger = logging.getLogger(__name__)


@dramatiq.actor(queue_name="maintenance", max_retries=0, time_limit=21_600_000)
def drain_access_governance() -> None:
    """Run queued record, principal and rule work until the queue is empty.

    Concurrent drains are safe: work is leased with SKIP LOCKED, so each item is
    held by one drain at a time.
    """
    from backend.modules.permissions.data_access.governance_worker import drain

    _runtime.refresh_settings_overrides()
    handled = drain(_runtime.get_session)
    logger.info("Access governance handled %d item(s)", handled)


#: Its own queue, so a view-as step never waits behind ``maintenance``. That
#: queue is leased one message at a time per worker process
#: (``WORKER_QUEUE_PREFETCH``), so a "View as" kick would sit behind
#: scheduled tasks, read-cache refreshes and other drains far longer than its
#: own work takes.
VIEW_AS_QUEUE = "access_interactive"


@dramatiq.actor(queue_name=VIEW_AS_QUEUE, priority=-100, max_retries=0, time_limit=120_000)
def prepare_view_as(work_id: str) -> None:
    """Run the named view-as step now. A no-op when a drain already took it."""
    from backend.modules.permissions.data_access.governance_worker import run_view_as_job

    _runtime.refresh_settings_overrides()
    ran = run_view_as_job(_runtime.get_session, uuid.UUID(work_id))
    logger.info("View-as step %s %s", work_id, "ran" if ran else "was already taken")


@dramatiq.actor(queue_name=VIEW_AS_QUEUE, priority=-100, max_retries=0, time_limit=120_000)
def prepare_guest_grants(guest_id: str) -> None:
    """Refresh a newly signed-in guest's grants now. A no-op when a drain took them."""
    from backend.modules.permissions.data_access.governance_worker import run_principal_refreshes

    _runtime.refresh_settings_overrides()
    ran = run_principal_refreshes(_runtime.get_session, "guest", guest_id)
    logger.info("Guest %s grant refresh ran %d item(s)", guest_id, ran)


def kick_guest_grants(guest_id: uuid.UUID) -> None:
    """Refresh a guest's grants on the interactive lane, as their sign-in waits.

    Admitted at deployment scope for the reason ``kick_access_governance``
    gives. The refreshes are committed, so a drain also runs them: when the
    lane cannot be reached, the drain is kicked instead.
    """
    _send_interactive(prepare_guest_grants, guest_id, "the grant refresh of guest")


def kick_view_as(work_id: uuid.UUID) -> None:
    """Prepare a view-as session on its own lane.

    Admitted at deployment scope for the reason ``kick_access_governance``
    gives. The step is committed, so any drain also runs it: when the lane
    cannot be reached, the drain is kicked instead.
    """
    _send_interactive(prepare_view_as, work_id, "view-as step")


def _send_interactive(actor: Any, target: uuid.UUID, what: str) -> None:
    """Send committed interactive work at deployment scope, or kick the drain that also runs it."""
    try:
        actor.send_with_options(args=(str(target),), tenant_id=None)
    except Exception:  # noqa: BLE001
        logger.warning("Could not queue %s %s", what, target, exc_info=True)
        kick_access_governance()


def kick_access_governance() -> None:
    """Ask a worker to drain now instead of waiting for the next scheduled tick.

    The drain is deployment work: it claims every tenant's queued access work,
    a "View as" step first. Sent from a request it would otherwise carry the
    caller's tenant, and resource metering would admit it against that
    tenant's job slots. When the tenant's pipelines hold every slot,
    the drain a "View as" switch kicked would be deferred 60 s at a time and the
    switch would wait behind unrelated pipeline traffic. ``tenant_id=None`` admits
    it at deployment scope, as the scheduler's safety-net drain already is.

    Best effort: the work is already committed, and the scheduler drains it
    within a minute even when this message cannot be sent.
    """
    try:
        drain_access_governance.send_with_options(tenant_id=None)
    except Exception:  # noqa: BLE001
        logger.warning("Could not queue an access governance drain", exc_info=True)


#: Batches one held-record drain runs before it returns (25 records each). A
#: bulk load larger than this is finished by the next drain the scheduler's
#: hold loop sends, so one message never occupies the lane for long.
HELD_BATCHES_PER_DRAIN = 20
#: Set while a held-record drain is queued or running, so the hold loop keeps
#: at most one on the lane however often it sees holds, and "View as" steps on
#: the same lane are never crowded out. The running drain renews it every
#: batch, and the TTL frees it when a message or a worker is lost.
HELD_DRAIN_KEY = "access:held_drain"
HELD_DRAIN_TTL_SECONDS = 60


@dramatiq.actor(queue_name=VIEW_AS_QUEUE, max_retries=0, time_limit=600_000)
def drain_held_records() -> None:
    """Classify held records now, apart from rule work and other refreshes."""
    from backend.modules.permissions.data_access.governance_worker import drain_held_batch

    _runtime.refresh_settings_overrides()
    handled = 0
    try:
        for _ in range(HELD_BATCHES_PER_DRAIN):
            _renew_held_marker()
            batch = drain_held_batch(_runtime.get_session)
            if not batch:
                break
            handled += batch
    finally:
        # Freed at once, so records held while this drain ran get the next one
        # within one pass of the hold loop.
        _free_held_marker()
    if handled:
        logger.info("Held-record drain classified %d record(s)", handled)


def _renew_held_marker() -> None:
    from backend.core.clients.redis import get_redis

    try:
        get_redis().expire(HELD_DRAIN_KEY, HELD_DRAIN_TTL_SECONDS)
    except Exception:  # noqa: BLE001
        # The drain itself must still run; the marker expires on its own.
        logger.warning("Could not renew the held-record drain marker", exc_info=True)


def _free_held_marker() -> None:
    from backend.core.clients.redis import get_redis

    try:
        get_redis().delete(HELD_DRAIN_KEY)
    except Exception:  # noqa: BLE001
        logger.warning("Could not free the held-record drain marker", exc_info=True)


def kick_held_records() -> bool:
    """Queue a held-record drain unless one is queued or running; returns whether one was sent.

    Sent at deployment scope (``tenant_id=None``) for the reason
    ``kick_access_governance`` gives. A second drain racing past an expired
    marker is safe: records are leased with SKIP LOCKED.
    """
    from backend.core.clients.redis import get_redis

    client = get_redis()
    if not client.set(HELD_DRAIN_KEY, "1", nx=True, ex=HELD_DRAIN_TTL_SECONDS):
        return False
    try:
        drain_held_records.send_with_options(tenant_id=None)
    except Exception:
        client.delete(HELD_DRAIN_KEY)
        raise
    return True
