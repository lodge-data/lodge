"""Recompute a hosted app's recently used reads, per viewer, before the viewer asks.

An entry of the viewer read cache (``viewer_read_cache``) is valid only at the
version it was computed at, so a write to any of its inputs, or a republish (a
new revision is a new identity), leaves the next load to compute every read
again. This module does that computation ahead of the viewer, for the reads each
viewer actually made recently, as that same viewer:

* The publication is resolved by id and checked exactly as a link is
  (revoked, unbound or unreleasable publications warm nothing), and the read's
  project must still be the publication's or an approved source.
* The read runs as the recorded principal and nobody wider, inside the same read
  scope (tenant, Main, row-level security, public disclosure, statement budget)
  and through the same handler and encoder as a request. Its bytes are stored
  under the identity and fence the request computes, so they are served only to
  that principal, after that principal authenticates and is admitted again, and
  only while every input is unchanged.
* Nothing is recomputed while the host or the database is busy, and an entry
  already current is left alone.
"""

from __future__ import annotations

import asyncio
import functools
import inspect
import logging
import uuid
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

from fastapi import HTTPException, Request
from pydantic import TypeAdapter

from backend.api.deps import get_session
from backend.api.ontology.read_cache_refresh import host_busy
from backend.api.public_apps import viewer_read_cache, viewer_read_specs
from backend.api.public_apps.caching import payload_encoder
from backend.api.public_apps.ontology import PUBLIC_ONTOLOGY_READS
from backend.api.public_apps.reads import PublicRead, source_route
from backend.api.public_apps.scope import PublicAppRequest
from backend.api.public_apps.type_limits import TypeLimit, type_limit
from backend.api.public_apps.wrapping import public_result
from backend.config import settings
from backend.core.auth.base import AuthUser
from backend.modules.guests.viewer import AppViewer
from backend.modules.ontology.read_cache import store
from backend.modules.public_apps import PublicAppScope, PublicAppUnavailable
from backend.modules.public_apps.media_scope import reading_project
from backend.modules.public_apps.service import resolve_publication_by_id

logger = logging.getLogger(__name__)

#: Most recorded reads one run considers for one publication.
WARM_READS_PER_RUN = 120
#: Reads one run computes at once: a cold load's slowest reads finish together
#: instead of one after another, and the database sees at most this many.
WARM_CONCURRENCY = 4

WARMED = "warmed"
CURRENT = "current"
SKIPPED = "skipped"

_CACHED_READS: dict[str, PublicRead] = {
    read.operation_id: read for read in PUBLIC_ONTOLOGY_READS if read.cached
}


def lease_scope(publication_id: uuid.UUID) -> str:
    return f"pubread-warm:{publication_id}"


def _viewer(recorded: Mapping[str, Any] | None) -> AppViewer | None:
    if recorded is None:
        return None
    user_id, guest_id = recorded.get("user_id"), recorded.get("guest_id")
    return AppViewer(
        guest_id=uuid.UUID(guest_id) if guest_id else None,
        user_id=uuid.UUID(user_id) if user_id else None,
        display_name=str(recorded.get("display_name") or ""),
        email=None,
        is_minor=False,
        method=recorded.get("method") or "lodge_session",
        subject=str(user_id or guest_id),
        subject_hash=str(recorded.get("subject_hash") or ""),
    )


def _synthetic_request(params: Mapping[str, Any]) -> Request:
    """A request that names the read's own parameters, as the viewer's request did.

    Handlers pass the request on to code that may read it; an empty one would make
    every warmed read look like the same request there.
    """

    query = {name: value for name, value in params.items() if value is not None}
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": [],
            "query_string": urlencode(query, doseq=True).encode(),
        }
    )


@functools.lru_cache(maxsize=256)
def _cached_adapter(annotation: Any) -> TypeAdapter[Any]:
    return TypeAdapter(annotation)


def _adapter(annotation: Any) -> TypeAdapter[Any]:
    """A handler parameter's validator, built once: the warmer rebuilds calls every run."""

    try:
        return _cached_adapter(annotation)
    except TypeError:  # An unhashable annotation is validated without the cache.
        return TypeAdapter(annotation)


def rebuild_call(
    read: PublicRead, params: Mapping[str, Any], principal: AuthUser, request: Request
) -> dict[str, Any] | None:
    """The handler arguments ``params`` recorded, typed as the handler declares them.

    ``None`` when the recorded arguments no longer fit the handler (a deploy changed
    its signature); such a read is left for the viewer to compute.
    """

    call: dict[str, Any] = {}
    parameters = viewer_read_cache.endpoint_parameters(read.endpoint)
    for name, parameter in parameters.items():
        if name == "user":
            call[name] = principal
        elif parameter.annotation is Request:
            call[name] = request
        elif name in params:
            call[name] = _adapter(parameter.annotation).validate_python(params[name])
        elif parameter.default is inspect.Parameter.empty:
            return None
    if viewer_read_cache.request_params(call) != dict(params):
        return None
    return call


def _compute(read: PublicRead, call: dict[str, Any]) -> Any:
    if inspect.iscoroutinefunction(read.endpoint):
        return asyncio.run(read.endpoint(**call))
    return read.endpoint(**call)


@dataclass
class _Planned:
    """One distinct read to warm: its current cache place and how to compute it."""

    read: PublicRead
    app: PublicAppRequest
    request: Request
    call: dict[str, Any]
    project: uuid.UUID
    entry: viewer_read_cache.ViewerRead
    recorded: list[str]
    limit: TypeLimit | None = None


def _plan(
    scope: PublicAppScope,
    spec: Mapping[str, Any],
    fences: dict[tuple[uuid.UUID, str], str | None],
) -> _Planned | None:
    """Where one recorded read is cached now, or ``None`` when it cannot be warmed."""

    read = _CACHED_READS.get(str(spec.get("read")))
    project = uuid.UUID(str(spec["project_id"]))
    if read is None or (project != scope.project_id and project not in scope.source_project_ids):
        return None
    app = PublicAppRequest(scope=scope, token="", viewer=_viewer(spec.get("viewer")))
    request = _synthetic_request(spec["params"])
    call = rebuild_call(read, spec["params"], app.principal, request)
    if call is None:
        return None
    with app.read_scope(), reading_project(project):
        try:
            limit = type_limit(app, read.types, project)
            if limit is not None:
                limit.admit(call)
        except HTTPException:
            return None  # The app no longer gives this read's records out.
        if (project, read.operation_id) in fences:
            entry = viewer_read_cache.open_read(
                None, app, read=read.operation_id, call=call, project_id=project, fences=fences
            )
        else:
            with get_session() as session:
                entry = viewer_read_cache.open_read(
                    session,
                    app,
                    read=read.operation_id,
                    call=call,
                    project_id=project,
                    fences=fences,
                )
    if entry is None:
        return None
    return _Planned(read, app, request, call, project, entry, [str(spec["identity"])], limit)


def _warm(planned: _Planned) -> str:
    """Compute one planned read as its viewer and store it at its version."""

    with planned.app.read_scope(), reading_project(planned.project):
        result = _compute(planned.read, planned.call)
        if planned.limit is not None:
            result = planned.limit.result(result)
    encode = payload_encoder(source_route(planned.read).response_model)
    response = public_result(
        planned.app, planned.request, result, encode=encode, omit=planned.read.omit
    )
    body = viewer_read_cache.storable_body(response)
    if body is None:
        return SKIPPED
    viewer_read_cache.store_body(planned.entry, body, response.headers["etag"], response.media_type)
    return WARMED


def _warm_or_back_off(planned: _Planned) -> str:
    try:
        return _warm(planned)
    except Exception:  # noqa: BLE001 - one unwarmable read must not stop the rest
        logger.warning(
            "Hosted-app read warm failed read=%s", planned.read.operation_id, exc_info=True
        )
        for identity in planned.recorded:
            store.mark_refresh_failed(identity)
        return SKIPPED


def warm_publication(publication_id: uuid.UUID) -> dict[str, int]:
    """Warm the publication's recently used reads; counts by outcome.

    Each distinct read is computed once, however many recorded specs map to it
    (a deploy or republish gives every read a new identity), and the specs a
    request can no longer produce are forgotten. The project's version is taken
    once per read kind, before any computation; current entries are found from
    their headers in one round trip, and the rest run ``WARM_CONCURRENCY`` at a
    time while the host is not busy.
    """

    outcomes = {WARMED: 0, CURRENT: 0, SKIPPED: 0}
    with get_session() as session:
        try:
            scope = resolve_publication_by_id(session, publication_id)
        except PublicAppUnavailable:
            return outcomes
    specs = viewer_read_specs.recent_specs(
        publication_id,
        within_seconds=settings.read_cache_refresh_recent_seconds,
        limit=WARM_READS_PER_RUN,
    )
    fences: dict[tuple[uuid.UUID, str], str | None] = {}
    planned: dict[str, _Planned] = {}
    superseded: list[str] = []
    for spec in specs:
        try:
            plan = _plan(scope, spec, fences)
        except Exception:  # noqa: BLE001 - one unplannable read must not stop the rest
            logger.warning(
                "Hosted-app read warm plan failed read=%s", spec.get("read"), exc_info=True
            )
            store.mark_refresh_failed(str(spec["identity"]))
            plan = None
        if plan is None:
            outcomes[SKIPPED] += 1
        else:
            if spec["identity"] != plan.entry.identity:
                superseded.append(str(spec["identity"]))
            if plan.entry.identity in planned:
                planned[plan.entry.identity].recorded.append(str(spec["identity"]))
            else:
                planned[plan.entry.identity] = plan
    viewer_read_specs.forget_specs(publication_id, superseded)
    current = store.current_identities(
        [(identity, plan.entry.fence) for identity, plan in planned.items()]
    )
    outcomes[CURRENT] += len(current)
    pending = [plan for identity, plan in planned.items() if identity not in current]
    if not pending:
        return outcomes
    with ThreadPoolExecutor(max_workers=WARM_CONCURRENCY) as pool:
        while pending:
            with get_session() as session:
                if host_busy(session):
                    break
            batch, pending = pending[:WARM_CONCURRENCY], pending[WARM_CONCURRENCY:]
            for outcome in pool.map(_warm_or_back_off, batch):
                outcomes[outcome] += 1
    return outcomes


__all__ = ["CURRENT", "SKIPPED", "WARMED", "WARM_READS_PER_RUN", "lease_scope", "warm_publication"]
