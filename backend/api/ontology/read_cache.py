"""Serve entity reads from stored bytes, only where the bytes are the same for everyone.

A route opens a lookup after it has authenticated the caller and enforced project
and content-read controls; those never move into the cache. The lookup then
decides, from the project's fence, whether the response is caller-invariant and,
if so, whether bytes computed at the current data version are stored:

* **hit**: ``lookup.response`` holds the stored bytes (or a 304). The route records
  the audit and disclosure events of a read exactly as it does for a computed one,
  with the same decision lists, then returns the response.
* **miss**: the route computes as before. ``respond`` encodes the payload once,
  returns those bytes with a strong ``ETag``, and stores them after the response
  has been sent.
* **dependent** (a policy, marking or subject scope can apply): the lookup is
  inert and ``respond`` returns the payload untouched, so the route serves
  exactly what it served before the cache existed.

Stored bytes are gzip. A client that accepts gzip receives them as stored, with
``Content-Encoding: gzip`` (nginx leaves an encoded response alone); others
receive them decompressed.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from fastapi import Request, Response
from prometheus_client import Counter
from pydantic import TypeAdapter
from sqlmodel import Session
from starlette.background import BackgroundTask

from backend.config import settings
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.modules.ontology.read_cache import store
from backend.modules.ontology.read_cache.fence import (
    FenceExtension,
    ReadFence,
    capability_class,
    read_fence,
)
from backend.modules.ontology.read_cache.identity import (
    etag_matches,
    gzip_etag,
    request_identity,
    response_etag,
)

_OUTCOMES = Counter(
    "lodge_read_cache_total",
    "Entity reads by how the response cache treated them.",
    labelnames=("surface", "outcome"),
)
_BODY = TypeAdapter(dict[str, Any])
_CACHE_CONTROL = "private, no-cache"


def encode_body(payload: dict[str, Any]) -> bytes:
    """The bytes FastAPI writes for a ``documented()`` response: validate, dump JSON."""

    return _BODY.dump_json(_BODY.validate_python(payload, from_attributes=True), by_alias=True)


def _accepts_gzip(request: Request) -> bool:
    """True when ``Accept-Encoding`` admits gzip with a non-zero quality.

    ``gzip;q=0`` (or ``*;q=0`` with no explicit gzip) is an explicit refusal
    (RFC 9110 12.5.3), so such a client gets the identity body.
    """

    return accepts_gzip_header(request.headers.get("accept-encoding", ""))


def accepts_gzip_header(header: str) -> bool:
    explicit: float | None = None
    wildcard: float | None = None
    for part in header.split(","):
        coding, *params = (piece.strip() for piece in part.split(";"))
        coding = coding.lower()
        if not coding:
            continue
        quality = 1.0
        for param in params:
            key, _, value = param.partition("=")
            if key.strip().lower() == "q":
                try:
                    quality = float(value)
                except ValueError:
                    quality = 0.0
        if coding in {"gzip", "x-gzip"}:
            explicit = quality if explicit is None else max(explicit, quality)
        elif coding == "*":
            wildcard = quality
    if explicit is not None:
        return explicit > 0
    return wildcard is not None and wildcard > 0


@dataclass
class ReadCacheLookup:
    """One request's view of the cache. ``response`` is set on a hit or a 304."""

    surface: str
    #: Set when the project's fence says the response is the same for every caller.
    cacheable: bool = False
    identity: str = ""
    fence: str = ""
    etag: str = ""
    response: Response | None = None
    hit_surface: str = ""
    hit_disclosure: dict[str, Any] = field(default_factory=dict)
    #: What a worker needs to recompute this response with no caller: see ``refresh_spec``.
    spec: dict[str, Any] | None = None

    def respond(
        self,
        payload: dict[str, Any],
        *,
        surface: str,
        disclosure: dict[str, Any],
        persist: bool = True,
    ) -> Response | dict[str, Any]:
        """Encode the payload and optionally store it after the response is sent."""

        if not self.cacheable:
            return payload
        _OUTCOMES.labels(self.surface, "miss").inc()
        body = encode_body(payload)
        return Response(
            content=body,
            media_type="application/json",
            headers={"ETag": self.etag, "Cache-Control": _CACHE_CONTROL, "Vary": "Accept-Encoding"},
            background=BackgroundTask(self._store, body, surface, disclosure) if persist else None,
        )

    def _store(self, body: bytes, surface: str, disclosure: dict[str, Any]) -> None:
        store_encoded(
            identity=self.identity,
            fence=self.fence,
            body=body,
            surface=surface,
            disclosure=disclosure,
            spec=self.spec,
            recent=True,
        )


def store_encoded(
    *,
    identity: str,
    fence: str,
    body: bytes,
    surface: str,
    disclosure: dict[str, Any],
    spec: dict[str, Any] | None,
    recent: bool,
) -> bool:
    """Store encoded response bytes under ``identity`` at ``fence``.

    The one writer of entries, shared by the request path (after the response is
    sent) and the refresher, so both store the same header, validator and spec.
    """

    return store.write_entry(
        identity=identity,
        fence=fence,
        etag=response_etag(identity, fence),
        details={"surface": surface, "disclosure": disclosure},
        gzip_body=store.compress(body),
        spec=spec,
        recent=recent,
    )


def response_fence(fence: ReadFence, scoped_version: str | None = None) -> str:
    """The version a stored response is computed at: the data version, plus its fence
    extensions. Shared by the request path and the refresher."""

    value = f"{fence.data_version}|{fence.extension_fence or ''}"
    return f"{value}|open-entity-page:{scoped_version}" if scoped_version is not None else value


def refresh_spec(
    *,
    surface: str,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    branch_id: uuid.UUID | None,
    capabilities: tuple[str, ...],
    entity_type: str | None,
    request: dict[str, Any],
) -> dict[str, Any]:
    """The canonical request of a cached response and nothing about who asked.

    Everything here is already part of the response's identity (surface, project,
    tenant, branch, capability class, normalized request). No user, role, token or
    address is stored, so a worker can recompute the response as the system.
    """

    return {
        "surface": surface,
        "project_id": str(project_id),
        "tenant_id": str(tenant_id) if tenant_id is not None else None,
        "branch_id": str(branch_id) if branch_id is not None else None,
        "capability_class": list(capabilities),
        "entity_type": entity_type,
        "request": request,
    }


def open_lookup(
    session: Session,
    request: Request,
    *,
    surface: str,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    capabilities: frozenset[str],
    entity_type: str | None,
    spec: Callable[[], dict[str, Any]],
    eligible: bool = True,
    fence_extensions: Sequence[FenceExtension] = (),
    conditional: bool = False,
    replay: Callable[[], dict[str, Any]] | None = None,
    relationships: bool = False,
    scoped_invariant_fence: Callable[[Session], str | None] | None = None,
) -> ReadCacheLookup:
    """Consult the cache for a request that is already authenticated and authorized.

    ``spec`` builds the normalized request and runs only when the cache is on and
    the request is eligible. ``fence_extensions`` are inputs the project-level log
    cannot see (a cohort's summary sources): the fence probe reads them in the same
    statement, and the read is cached only when every one of them is fenced.
    ``eligible`` is false for request shapes whose inputs are not all versioned.
    ``replay`` builds the request a worker needs to recompute the response with no
    caller (``refresh_spec``).
    ``relationships`` marks a read that returns relationships: its fence also probes
    relationship policies and markings and requires the relationship version triggers.
    """

    lookup = ReadCacheLookup(surface=surface)
    if not settings.read_cache_enabled:
        return lookup
    if not eligible:
        _OUTCOMES.labels(surface, "ineligible").inc()
        return lookup
    branch_id = current_project_branch_id()
    fence = read_fence(
        session,
        project_id=project_id,
        entity_type=entity_type,
        relationships=relationships,
        extensions=fence_extensions,
    )
    scoped_version: str | None = None
    if not fence.invariant:
        if (
            scoped_invariant_fence is not None
            and fence.triggers_installed
            and not fence.own_writes
            and fence.dependent == ("record_access",)
        ):
            scoped_version = scoped_invariant_fence(session)
        if scoped_version is None:
            _OUTCOMES.labels(surface, "dependent").inc()
            return lookup
    if fence.extension_fence is None:
        # An input outside the version log is unfenced (a cohort source never
        # summarized, or direct observations): the response is computed each time.
        _OUTCOMES.labels(surface, "ineligible").inc()
        return lookup
    capabilities_key = capability_class(capabilities)
    identity = request_identity(
        surface=surface,
        project_id=project_id,
        tenant_id=tenant_id,
        branch_id=branch_id,
        capability_class=capabilities_key,
        spec=spec(),
    )
    if replay is not None:
        lookup.spec = refresh_spec(
            surface=surface,
            project_id=project_id,
            tenant_id=tenant_id,
            branch_id=branch_id,
            capabilities=capabilities_key,
            entity_type=entity_type,
            request=replay(),
        )
    lookup.cacheable = True
    lookup.identity = identity
    lookup.fence = response_fence(fence, scoped_version)
    lookup.etag = response_etag(identity, lookup.fence)

    # Recording the hit happens after the response is sent and at most once a
    # minute per entry and process, so it never adds to a request's latency.
    recorded = BackgroundTask(store.touch, identity) if store.touch_due(identity) else None
    if conditional and etag_matches(request.headers.get("if-none-match"), lookup.etag):
        # The validator names the request and the data version, not stored
        # bytes: a client holding it holds this response, so it is current
        # whether or not an entry is stored (evicted, or written elsewhere).
        _OUTCOMES.labels(surface, "not_modified").inc()
        lookup.hit_surface = surface
        lookup.response = Response(
            status_code=304,
            headers={"ETag": lookup.etag, "Cache-Control": _CACHE_CONTROL},
            background=recorded,
        )
        return lookup
    entry = store.read_entry(identity, lookup.fence)
    if entry is None:
        return lookup
    lookup.hit_surface = str(entry.details.get("surface") or surface)
    lookup.hit_disclosure = dict(entry.details.get("disclosure") or {})
    _OUTCOMES.labels(surface, "hit").inc()
    headers = {"Cache-Control": _CACHE_CONTROL, "Vary": "Accept-Encoding"}
    if _accepts_gzip(request):
        lookup.response = Response(
            content=entry.gzip_body,
            media_type="application/json",
            headers={**headers, "ETag": gzip_etag(lookup.etag), "Content-Encoding": "gzip"},
            background=recorded,
        )
    else:
        lookup.response = Response(
            content=entry.body(),
            media_type="application/json",
            headers={**headers, "ETag": lookup.etag},
            background=recorded,
        )
    return lookup


__all__ = [
    "ReadCacheLookup",
    "encode_body",
    "open_lookup",
    "refresh_spec",
    "response_fence",
    "store_encoded",
]
