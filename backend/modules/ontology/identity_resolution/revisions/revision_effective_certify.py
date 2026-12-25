"""Certify an active revision whose effective membership set was never persisted.

Activation persists the set (``revision_switch.mark_revision_active``) and a
baseline revision persists its empty set when it is created. A revision that
reached ``active`` some other way (a baseline from before that fix, or a
pointer adopted from the table) has no completion certificate, and every read
of it walks the revision chain inside the read statement. On a large
project a baseline revision without a certificate makes each entity directory
page cost seconds of database time.

Reads never persist the set themselves. They call
:func:`request_effective_membership_certification`, which enqueues the worker
job at most once per revision while a request is pending; the read keeps the
in-statement walk as its fallback until the certificate lands. A scheduled
sweep (``active_revision_access.uncertified_active_revisions``) backfills any
active revision nobody has read.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.identity_resolution import GRAPH_REVISION_ACTIVE, EntityGraphRevision
from backend.modules.ontology.identity_resolution.revisions.revision_effective_store import (
    effective_memberships_certified,
    persist_effective_memberships,
)
from backend.modules.ontology.identity_resolution.revisions.revision_helpers import (
    lock_entity_graph_revision_project,
)

logger = logging.getLogger(__name__)

#: How long one request suppresses another for the same revision. Long enough
#: that a busy read path enqueues once, short enough that a lost message is
#: retried by the next read soon after.
REQUEST_TTL_SECONDS = 300

_REQUEST_KEY = "lodge:effective-membership-certify:{revision_id}"
_requested_at: dict[uuid.UUID, float] = {}
_requested_lock = threading.Lock()


def certify_active_revision(session: Session, *, revision_id: uuid.UUID) -> int | None:
    """Persist the effective set of ``revision_id`` if it is active and uncertified.

    Returns the persisted membership count, or ``None`` when there was nothing
    to do. Runs under the project's revision lock, the lock compilation and
    activation hold while they write membership deltas, so the walk it
    persists cannot race a delta write. The caller commits.
    """

    owner = session.execute(
        text(
            "SELECT tenant_id, project_id, project_branch_id "
            "FROM entity_graph_revisions WHERE id = :id"
        ),
        {"id": revision_id},
    ).one_or_none()
    if owner is None:
        return None
    # The revision's own scope: Main cannot see a branch's revision row.
    with selected_branch_scope(owner.project_branch_id):
        lock_entity_graph_revision_project(
            session, tenant_id=owner.tenant_id, project_id=owner.project_id
        )
        # Read under the lock: an activation may have superseded or certified
        # it while this job waited.
        revision = session.get(EntityGraphRevision, revision_id, populate_existing=True)
        if revision is None or revision.status != GRAPH_REVISION_ACTIVE:
            return None
        if effective_memberships_certified(session, revision_id=revision.id):
            return None
        return persist_effective_memberships(session, revision=revision)


def request_effective_membership_certification(
    *, revision_id: uuid.UUID, tenant_id: uuid.UUID | None
) -> None:
    """Enqueue certification once per pending request. Never raises.

    A process-local memo stops one process from asking twice; a Redis key
    stops every other process. Without Redis the memo alone still bounds a
    process to one request per revision per ``REQUEST_TTL_SECONDS``.
    """

    now = time.monotonic()
    with _requested_lock:
        previous = _requested_at.get(revision_id)
        if previous is not None and now - previous < REQUEST_TTL_SECONDS:
            return
        _requested_at[revision_id] = now
    try:
        if not _claim_request(revision_id):
            return
        from backend.workers.effective_memberships import certify_effective_memberships_actor

        certify_effective_memberships_actor.send_with_options(
            kwargs={"revision_id": str(revision_id)},
            tenant_id=str(tenant_id) if tenant_id is not None else None,
        )
    except Exception:
        logger.exception("failed to request effective membership certification for %s", revision_id)


def release_effective_membership_request(revision_id: uuid.UUID) -> None:
    """Let the next read request again (the job finished, whatever its outcome)."""

    try:
        from backend.core.clients.redis import get_redis

        get_redis().delete(_REQUEST_KEY.format(revision_id=revision_id))
    except Exception:
        logger.warning("could not release effective membership request for %s", revision_id)


def _claim_request(revision_id: uuid.UUID) -> bool:
    try:
        from backend.core.clients.redis import get_redis

        return bool(
            get_redis().set(
                _REQUEST_KEY.format(revision_id=revision_id),
                "1",
                nx=True,
                ex=REQUEST_TTL_SECONDS,
            )
        )
    except Exception:
        logger.warning(
            "effective membership request dedupe unavailable; enqueueing %s anyway", revision_id
        )
        return True


__all__ = [
    "REQUEST_TTL_SECONDS",
    "certify_active_revision",
    "release_effective_membership_request",
    "request_effective_membership_certification",
]
