"""Merge proposals answered without scanning a large project on the request path.

Proposals group the distinct spellings of a project's string properties, which
on a large project reads hundreds of thousands of value rows (tens of seconds
with a cold cache). Every API replica used to keep its own copy for five
minutes, so each replica and every nginx retry re-ran the scan.

A request now computes inline only under a short deadline. When the caller may
read every record of the project on Main (the same admission the shared facet
summary uses), the result is kept in Redis with the project's data version, so
any replica serves it until the project's data changes. A scan that misses the
deadline is finished by a background job for such callers; the request answers
``MergeProposalsPending`` (503 with Retry-After) instead of holding a database
connection for minutes. When the data has changed since an entry was computed,
the entry is served while the job recomputes it. A caller who cannot read
every record is never served a shared entry and never queues the job: they get
an inline answer within a longer deadline, or ``MergeProposalsTimedOut``.

Redis failures are misses: the request falls back to the inline scan.
"""

from __future__ import annotations

import gzip
import json
import logging
import time
import uuid
from dataclasses import dataclass
from typing import Any, cast

import redis
from sqlmodel import Session

from backend.core.project_branches.namespace import branch_mutable_key
from backend.models.projects.projects import Project

logger = logging.getLogger(__name__)

#: Inline scan budget for a caller whose answer can be shared. A scan past it
#: is finished in the background, so the request returns promptly.
SHARED_INLINE_BUDGET_SECONDS = 8.0
#: Inline scan budget for a caller who cannot use the shared answer. There is
#: no background path for them, so they get the most nginx's 60 s allows.
PRIVATE_INLINE_BUDGET_SECONDS = 45.0
#: How long a client should wait before asking again while the job runs.
RETRY_AFTER_SECONDS = 15
#: Without the version triggers there is no data version to fence an entry
#: with, so it is trusted for this long instead.
UNFENCED_FRESH_SECONDS = 300.0
#: Unread entries are reclaimed; an entry is only served at its data version.
_ENTRY_TTL_SECONDS = 7 * 24 * 3600
#: One queued refresh per project at a time; longer than the job's time limit.
_REFRESH_GUARD_SECONDS = 20 * 60
_PREFIX = "lodge:merge-proposals:v1"


class MergeProposalsTimedOut(Exception):
    """A caller who cannot share the computed proposals ran out of inline time."""

    def __init__(self) -> None:
        super().__init__("Merge suggestions did not finish computing in time.")


class MergeProposalsPending(Exception):
    """The proposals are still being computed; ask again after ``retry_after``."""

    def __init__(self, retry_after: int = RETRY_AFTER_SECONDS) -> None:
        super().__init__("Merge suggestions are still being computed.")
        self.retry_after = retry_after


@dataclass(frozen=True)
class _Entry:
    version: str | None
    computed_at: float
    proposals: list[dict[str, Any]]


def _redis() -> redis.Redis:
    # The response cache's store client: bounded timeouts, and per-test isolation.
    from backend.modules.ontology.read_cache import store

    return store.write_client()


def _entry_key(project_id: uuid.UUID) -> str:
    # Entries exist only for Main (``_shared`` and the job's Main scope), so
    # every key resolves to the Main namespace.
    return branch_mutable_key(_PREFIX, project_id)


def _guard_key(project_id: uuid.UUID) -> str:
    return f"{_entry_key(project_id)}:refresh"


def _load(project_id: uuid.UUID) -> _Entry | None:
    try:
        raw = cast("bytes | None", _redis().get(_entry_key(project_id)))
    except redis.RedisError:
        logger.warning("merge proposal store unavailable for project %s", project_id)
        return None
    if raw is None:
        return None
    try:
        data = json.loads(gzip.decompress(raw))
        return _Entry(
            version=data["version"],
            computed_at=float(data["computed_at"]),
            proposals=list(data["proposals"]),
        )
    except (OSError, ValueError, KeyError, TypeError):
        logger.warning("discarding unreadable merge proposal entry for project %s", project_id)
        return None


def _store(project_id: uuid.UUID, version: str | None, proposals: list[dict[str, Any]]) -> None:
    body = gzip.compress(
        json.dumps(
            {"version": version, "computed_at": time.time(), "proposals": proposals}
        ).encode()
    )
    try:
        _redis().set(_entry_key(project_id), body, ex=_ENTRY_TTL_SECONDS)
    except redis.RedisError:
        logger.warning("could not store merge proposals for project %s", project_id)


def forget_merge_proposals(project_id: uuid.UUID) -> None:
    """Drop the stored proposals (after a merge, which changes them)."""

    try:
        _redis().delete(_entry_key(project_id))
    except redis.RedisError:
        logger.warning("could not drop merge proposals for project %s", project_id)


def _data_version(session: Session, project_id: uuid.UUID) -> str | None:
    """The project's data version, or ``None`` when no trigger maintains one."""

    from backend.modules.ontology.read_cache.fence import read_fence, triggers_installed

    if not triggers_installed(session):
        return None
    return read_fence(session, project_id=project_id, entity_type=None).data_version


def _current(entry: _Entry, version: str | None) -> bool:
    if version is None or entry.version is None:
        return time.time() - entry.computed_at < UNFENCED_FRESH_SECONDS
    return entry.version == version


def _shared(session: Session, project_id: uuid.UUID) -> bool:
    from backend.core.ontology.branch_scope import current_project_branch_id
    from backend.modules.ontology.property_values.facet_cache_eligibility import (
        cache_eligible,
    )

    return cache_eligible(
        session, project_id, current_project_branch_id=current_project_branch_id()
    )


def merge_proposals(session: Session, project: Project) -> list[dict[str, Any]]:
    """The project's merge proposals for this caller; raises ``MergeProposalsPending``."""

    from backend.modules.ontology.property_values.merge import (
        MergeProposalsDeadline,
        compute_merge_proposals,
    )

    if not _shared(session, project.id):
        try:
            return compute_merge_proposals(
                session, project, deadline=time.monotonic() + PRIVATE_INLINE_BUDGET_SECONDS
            )
        except MergeProposalsDeadline:
            # No background path serves this caller, so asking again would only
            # repeat the scan: this is final, not pending.
            raise MergeProposalsTimedOut() from None

    # Read before scanning, so a write landing during the scan leaves the entry
    # stale rather than labelled with a version it does not reflect.
    version = _data_version(session, project.id)
    entry = _load(project.id)
    if entry is not None:
        if not _current(entry, version) and _claim_refresh(project.id):
            _queue_refresh(project.id)
        return entry.proposals
    claimed = _claim_refresh(project.id)
    if claimed is False:
        # A scan or the job is already running; another would only compete with it.
        raise MergeProposalsPending()
    try:
        proposals = compute_merge_proposals(
            session, project, deadline=time.monotonic() + SHARED_INLINE_BUDGET_SECONDS
        )
    except MergeProposalsDeadline:
        if claimed:
            _queue_refresh(project.id)
        raise MergeProposalsPending() from None
    except BaseException:
        if claimed:
            release_merge_proposal_refresh(project.id)
        raise
    _store(project.id, version, proposals)
    if claimed:
        release_merge_proposal_refresh(project.id)
    return proposals


def refresh_merge_proposals(session: Session, project: Project) -> None:
    """Recompute and store the shared proposals; the background job's body.

    Runs as the trusted system on Main, so it counts every record of the
    project, which is exactly what a caller admitted to the shared entry reads.
    """

    from backend.modules.ontology.property_values.merge import compute_merge_proposals

    version = _data_version(session, project.id)
    entry = _load(project.id)
    if entry is not None and _current(entry, version):
        return
    _store(project.id, version, compute_merge_proposals(session, project))


def _claim_refresh(project_id: uuid.UUID) -> bool | None:
    """Claim the project's one scan; ``None`` when the store cannot say."""

    try:
        return bool(_redis().set(_guard_key(project_id), b"1", nx=True, ex=_REFRESH_GUARD_SECONDS))
    except redis.RedisError:
        return None


def _queue_refresh(project_id: uuid.UUID) -> None:
    """Hand the claimed scan to the background job, which releases the claim."""

    from backend.workers.property_merge_proposals import refresh_merge_proposals_actor

    try:
        refresh_merge_proposals_actor.send(str(project_id))
    except Exception:
        logger.exception("failed to queue the merge proposal refresh for project %s", project_id)
        release_merge_proposal_refresh(project_id)


def release_merge_proposal_refresh(project_id: uuid.UUID) -> None:
    try:
        _redis().delete(_guard_key(project_id))
    except redis.RedisError:
        logger.warning("could not release the merge proposal refresh guard for %s", project_id)


__all__ = [
    "MergeProposalsPending",
    "MergeProposalsTimedOut",
    "forget_merge_proposals",
    "merge_proposals",
    "refresh_merge_proposals",
    "release_merge_proposal_refresh",
]
