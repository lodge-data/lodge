"""Recompute cached responses after their data changed, so no visitor pays the miss.

An entry is fenced by its project's data version, so every write makes the entries
of that project stale and the next visitor computes them again (seconds to tens of
seconds for a large cohort). This module does that computation ahead of the
visitor, for the entries visitors actually use.

What may be recomputed is narrow, and every condition is re-checked here, not
assumed from when the entry was stored:

* The entry's *spec* is the normalized request and nothing about who made it
  (``read_cache.refresh_spec``). There is no principal to replay.
* The project or this read's inputs must still be caller-invariant at the moment
  of recomputation. If they are not, the spec is dropped: a response that can
  depend on the caller must never be precomputed for nobody.
* The computation runs with no user, recorded against the system actor with the
  reason "read cache refresh".
* It waits for the project to be quiet, and processes selected recent entries
  at most ``read_cache_refresh_per_project`` per run, and yields while the host or
  database is busy. A summary that is not already built is never built here: the
  summary projection machinery owns that work.
"""

from __future__ import annotations

import logging
import os
import uuid
from collections.abc import Iterable
from typing import Any

from fastapi import HTTPException
from sqlalchemy import text
from sqlmodel import Session

from backend.api.ontology import page_distributed_flight
from backend.api.ontology.entity_batch_models import SnapshotBatchRequest
from backend.api.ontology.entity_cohort import read_timeseries_summary_cohort
from backend.api.ontology.entity_cohort_cache import (
    COHORT_SURFACE,
    cohort_fence_extensions,
    storable_cohort,
)
from backend.api.ontology.entity_page_cache import PAGE_SURFACE, open_page_fence
from backend.api.ontology.entity_page_compute import PageQuery, compute_entity_page
from backend.api.ontology.entity_read_recorder import SystemReadRecorder
from backend.api.ontology.entity_summary_validation import validate_summary_request
from backend.api.ontology.read_budget import READ_BUDGET_SECONDS
from backend.api.ontology.read_cache import encode_body, response_fence, store_encoded
from backend.config import settings
from backend.core.db.statement_budget import statement_budget
from backend.modules.ontology.read_cache import store
from backend.modules.ontology.read_cache.fence import read_fence
from backend.modules.ontology.read_model_entities import project_tenant_id
from backend.modules.ontology.timeseries.summary_projection_wait import SummaryProjectionCold
from backend.modules.permissions.data_access.caller_dependence import (
    open_related_page_fence,
    open_summary_and_profile_fence,
)

logger = logging.getLogger(__name__)

#: Identities one worker run is handed; it recomputes at most the per-project bound.
CANDIDATES_PER_RUN = 16

# The maintenance worker has a ten-minute hard limit. Hold the global lease
# slightly longer so even a slow or canceled refresh cannot overlap another.
_RELATED_REFRESH_LEASE_SECONDS = 11 * 60


def _related_refresh_lease() -> page_distributed_flight.Lease | None:
    """Claim one deployment-wide slot, or skip maintenance if all are busy."""

    for slot in range(settings.read_cache_related_refresh_concurrency):
        lease = page_distributed_flight.claim(
            "related-page-refresh", str(slot), seconds=_RELATED_REFRESH_LEASE_SECONDS
        )
        if lease is None:
            return None
        if lease.token is not None:
            return lease
    return None


REFRESHED = "refreshed"
CURRENT = "current"
DROPPED = "dropped"
SKIPPED = "skipped"
FAILED = "failed"

_QUIET_SQL = text(
    """
    SELECT extract(epoch FROM now() - created_at)
    FROM read_cache_changes WHERE project_id = :project_id ORDER BY id DESC LIMIT 1
    """
)
_ACTIVE_SQL = text(
    "SELECT count(*) FROM pg_stat_activity "
    "WHERE state = 'active' AND backend_type = 'client backend' AND pid <> pg_backend_pid()"
)


class RefreshDeferred(Exception):
    """The recomputation would do work this module must not: build a summary."""


def _defer_summary_build() -> None:
    raise RefreshDeferred("the summary projection is not built; its own worker builds it")


def host_busy(session: Session) -> bool:
    """Whether the host or the database is loaded enough that refreshing should wait."""

    per_cpu = os.getloadavg()[0] / (os.cpu_count() or 1)
    if per_cpu > settings.read_cache_refresh_max_load_per_cpu:
        return True
    try:
        active = int(session.execute(_ACTIVE_SQL).scalar_one())
    except Exception:  # noqa: BLE001 - a missing view must not stop refreshing
        session.rollback()
        return False
    return active >= settings.read_cache_refresh_max_active_queries


def project_is_quiet(session: Session, project_id: uuid.UUID) -> bool:
    """Whether the project's data has not changed for ``read_cache_refresh_quiet_seconds``."""

    age = session.execute(_QUIET_SQL, {"project_id": project_id}).scalar_one_or_none()
    return age is None or float(age) >= settings.read_cache_refresh_quiet_seconds


def _store(
    spec: dict[str, Any],
    fence: str,
    payload: dict[str, Any],
    surface: str,
    disclosure: dict[str, Any],
) -> None:
    store_encoded(
        identity=spec["identity"],
        fence=fence,
        body=encode_body(payload),
        surface=surface,
        disclosure=disclosure,
        spec=spec,
        recent=False,
    )


def refresh_one(session: Session, spec: dict[str, Any]) -> str:
    """Recompute one entry if it is stale and still safe to precompute; the outcome."""

    replay = spec["request"]
    query = PageQuery.from_replay(replay) if replay["kind"] == "page" else None
    related = query is not None and query.related_replayable
    lease = _related_refresh_lease() if related else None
    if related and lease is None:
        return SKIPPED
    try:
        return _refresh_one(session, spec, query=query, related=related)
    finally:
        if lease is not None:
            page_distributed_flight.release(lease)


def _refresh_one(
    session: Session, spec: dict[str, Any], *, query: PageQuery | None, related: bool
) -> str:
    project_id = uuid.UUID(spec["project_id"])
    replay = spec["request"]
    tenant_id = project_tenant_id(session, project_id)
    if (str(tenant_id) if tenant_id is not None else None) != spec["tenant_id"]:
        store.forget(spec["identity"])
        return DROPPED
    page = replay["kind"] == "page"
    fence = read_fence(
        session,
        project_id=project_id,
        entity_type=spec["entity_type"],
        relationships=related,
        extensions=() if page else cohort_fence_extensions(tenant_id),
    )
    if page:
        assert query is not None
        if not query.replayable and not related:
            store.forget(spec["identity"])
            return DROPPED
        fence_key = response_fence(fence)
        scoped_version = None
        if not fence.invariant:
            if (
                fence.triggers_installed
                and not fence.own_writes
                and fence.dependent == ("record_access",)
            ):
                scoped_version = (
                    open_related_page_fence(session, project_id)
                    if related
                    else open_page_fence(session, project_id, query)
                )
            if scoped_version is None:
                store.forget(spec["identity"])
                return DROPPED
            fence_key = response_fence(fence, scoped_version)
        if spec.get("fence") == fence_key:
            return CURRENT
        if related and store.read_entry(spec["identity"], fence_key) is not None:
            return CURRENT
        payload, disclosure = compute_entity_page(
            session, query, project_id=project_id, tenant_id=tenant_id
        )
        if scoped_version is not None:
            current = read_fence(
                session,
                project_id=project_id,
                entity_type=spec["entity_type"],
                relationships=related,
            )
            if (
                not current.triggers_installed
                or current.own_writes
                or current.dependent != ("record_access",)
                or response_fence(current) != response_fence(fence)
            ):
                return SKIPPED
            current_scope = (
                open_related_page_fence(session, project_id)
                if related
                else open_page_fence(session, project_id, query)
            )
            if current_scope != scoped_version:
                return SKIPPED
        SystemReadRecorder(project_id)(session, surface=PAGE_SURFACE, details=disclosure)
        _store(spec, fence_key, payload, PAGE_SURFACE, disclosure)
        return REFRESHED
    scoped_version = None
    if not fence.invariant:
        if (
            fence.triggers_installed
            and not fence.own_writes
            and fence.dependent == ("record_access",)
        ):
            scoped_version = open_summary_and_profile_fence(session, project_id)
        if scoped_version is None:
            store.forget(spec["identity"])
            return DROPPED
    body = SnapshotBatchRequest.model_validate(replay["body"])
    summary = validate_summary_request(body)
    if body.cohort is None or summary is None:
        store.forget(spec["identity"])
        return DROPPED
    if fence.extension_fence is None:
        return SKIPPED
    fence_key = response_fence(fence, scoped_version)
    if spec.get("fence") == fence_key:
        return CURRENT
    recorded: list[tuple[str, dict[str, Any]]] = []

    def collect(session: Session, *, surface: str, details: dict[str, Any]) -> None:  # noqa: ARG001
        recorded.append((surface, details))

    result = read_timeseries_summary_cohort(
        session=session,
        project_id=project_id,
        tenant_id=tenant_id,
        recorder=collect,
        cohort=body.cohort,
        summary=summary,
        as_of=body.as_of,
        property_names=body.property_names or [],
        compute_gate=_defer_summary_build,
    )
    storable = storable_cohort(result)
    if storable is None:
        return SKIPPED
    if scoped_version is not None:
        current = read_fence(
            session,
            project_id=project_id,
            entity_type=spec["entity_type"],
            extensions=cohort_fence_extensions(tenant_id),
        )
        if (
            not current.triggers_installed
            or current.own_writes
            or current.dependent != ("record_access",)
            or response_fence(current) != response_fence(fence)
            or open_summary_and_profile_fence(session, project_id) != scoped_version
        ):
            return SKIPPED
    surface, disclosure = storable
    # Recorded only once the result is known to be stored, so an attempt that was
    # skipped leaves no audit row.
    recorder = SystemReadRecorder(project_id)
    for recorded_surface, details in recorded:
        recorder(session, surface=recorded_surface, details=details)
    _store(spec, fence_key, result, surface, disclosure)
    return REFRESHED


def refresh_project(
    session: Session, project_id: uuid.UUID, specs: Iterable[dict[str, Any]]
) -> dict[str, int]:
    """Recompute a project's stale entries in supplied order; outcomes by count."""

    outcomes: dict[str, int] = {}

    def count(outcome: str) -> None:
        outcomes[outcome] = outcomes.get(outcome, 0) + 1

    if not project_is_quiet(session, project_id):
        count("not_quiet")
        return outcomes
    for spec in specs:
        if outcomes.get(REFRESHED, 0) >= settings.read_cache_refresh_per_project:
            break
        if host_busy(session):
            count("busy")
            break
        try:
            with statement_budget(
                statement_ms=int(READ_BUDGET_SECONDS * 1000), total_seconds=READ_BUDGET_SECONDS
            ):
                count(refresh_one(session, spec))
        except (RefreshDeferred, SummaryProjectionCold):
            count(SKIPPED)
        except HTTPException:
            # The request no longer validates against the current API: its spec
            # can never be recomputed.
            session.rollback()
            store.forget(spec["identity"])
            count(DROPPED)
        except Exception:
            session.rollback()
            logger.exception("Read cache refresh failed for %s", spec.get("identity"))
            store.mark_refresh_failed(spec["identity"])
            count(FAILED)
    return outcomes


def candidate_groups(
    specs: Iterable[dict[str, Any]], *, limit: int
) -> list[tuple[uuid.UUID, uuid.UUID | None, str | None, list[dict[str, Any]]]]:
    """Group a bounded window by project, keeping its recency order."""

    groups: dict[tuple[str, str | None], tuple[str | None, list[dict[str, Any]]]] = {}
    for spec in specs:
        key = (spec["project_id"], spec["branch_id"])
        if key not in groups:
            groups[key] = (spec["tenant_id"], [])
        groups[key][1].append(spec)
    ordered = [
        (uuid.UUID(project), uuid.UUID(branch) if branch else None, tenant, members)
        for (project, branch), (tenant, members) in groups.items()
    ]
    return ordered[:limit]


def rotating_candidates(
    specs: list[dict[str, Any]], *, rotation: int, step: int
) -> list[dict[str, Any]]:
    """Visit a bounded portion of one project's recent entries on each job."""
    if not specs:
        return []
    start = (rotation * max(1, min(step, CANDIDATES_PER_RUN))) % len(specs)
    return (specs[start:] + specs[:start])[:CANDIDATES_PER_RUN]


__all__ = [
    "CANDIDATES_PER_RUN",
    "COHORT_SURFACE",
    "candidate_groups",
    "host_busy",
    "project_is_quiet",
    "refresh_one",
    "refresh_project",
    "rotating_candidates",
]
