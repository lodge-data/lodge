"""Hold a guest's sign-in until the grants it depends on are current.

Only an active guest holds rule grants, and their claims decide which rules
match, so a sign-in that activates a guest or changes their facts queues a
refresh of their grants (migration 0930 and the claim triggers). The refresh
runs in the worker, since a request session cannot write grants. Answering
before it ran let the app's first page read nothing: a customer opening their
first link saw an empty account.

Every sign-in path calls ``wait_for_guest_grants`` after it commits, from the
worker thread the route already runs it in. When nothing is pending it costs
one indexed lookup. A wait holds that thread, which the process shares with
every request it runs in a thread, so only a few sign-ins wait at once: past
that they are answered at once, as one that outlasts the bound is.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid

from backend.core.db.session import get_session
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.permissions.data_access.principal_work import guest_grants_pending

logger = logging.getLogger(__name__)

#: How long a sign-in waits for the refresh. It takes milliseconds on the
#: interactive lane; past this the session is issued anyway and the records
#: appear once the refresh lands.
GRANT_WAIT_SECONDS = 15.0
_FIRST_POLL_SECONDS = 0.02
_MAX_POLL_SECONDS = 0.25
#: Sign-ins that may wait at the same time in this process.
_CONCURRENT_WAITS = 4
_waits = threading.BoundedSemaphore(_CONCURRENT_WAITS)


def _pending(tenant_id: uuid.UUID | None, guest_id: uuid.UUID) -> bool:
    with get_session() as session, tenant_scope(tenant_id):
        return guest_grants_pending(session, str(guest_id))


def wait_for_guest_grants(tenant_id: uuid.UUID | None, guest_id: uuid.UUID) -> None:
    """Return once the guest has no grant refresh queued or running, or the bound passes.

    The session is already issued when this runs, so a failure here is logged
    and the sign-in still answers: the guest's grants are only ever fewer,
    never more, until the refresh lands.
    """

    try:
        _wait(tenant_id, guest_id)
    except Exception:
        logger.exception("guest %s signed in without waiting: the grant check failed", guest_id)


def _wait(tenant_id: uuid.UUID | None, guest_id: uuid.UUID) -> None:
    if not _pending(tenant_id, guest_id):
        return
    from backend.workers.access_governance import kick_guest_grants

    kick_guest_grants(guest_id)
    if not _waits.acquire(blocking=False):
        logger.warning(
            "guest %s signed in without waiting: too many sign-ins are waiting", guest_id
        )
        return
    try:
        _poll(tenant_id, guest_id)
    finally:
        _waits.release()


def _poll(tenant_id: uuid.UUID | None, guest_id: uuid.UUID) -> None:
    deadline = time.monotonic() + GRANT_WAIT_SECONDS
    delay = _FIRST_POLL_SECONDS
    while _pending(tenant_id, guest_id):
        if time.monotonic() >= deadline:
            logger.warning("guest %s signed in before their grants were refreshed", guest_id)
            return
        time.sleep(delay)
        delay = min(delay * 2, _MAX_POLL_SECONDS)
