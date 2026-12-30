"""Serve a hosted app's ontology reads from stored bytes, per viewer, at an exact version.

A hosted app's reads run as the viewer: row-level security and the handler's own
checks decide what that principal sees. A stored response is therefore keyed by
everything that can change it:

* the **identity** (``read_identity``): the deployed build, the publication and
  its revision, the read, the project, tenant and branch it runs in, the
  viewer's principal (kind, id, confinement), and the normalized request;
* the **fence** (``lodge_public_app_read_fence``): the project's active graph
  revision and the journal version of every table the read and its row-level
  security consult (``READ_INPUTS``), including every grant, rule, tuple, hold,
  membership, role and publication setting that decides the viewer's visibility.
  Any committed write to one of them that the read can observe changes the
  fence, so a revoked grant or a changed record is never served from an older
  entry. Changes only some reads observe journal a facet (``read_inputs``).

A project linked to other projects' records takes its version over every project
those links reach, in either direction, because their records and access decide
what the read returns too. The fence is NULL, and the read is computed every time,
where sharing a result across time is not provably exact: a FERPA, IRB or
export-controlled project among them (each read records or checks something), or a
transaction that has itself written an input. View-as sessions are never cached.

Authentication, admission and the publication's own checks run on every request
before this module is consulted; only the handler's computation is reused. Bytes
live in the shared response store (``modules/ontology/read_cache/store``):
gzip, bounded per entry and in total, with a TTL that only reclaims unused
entries. Each stored read also keeps a *warm spec* so the warmer
(``viewer_read_warm``) can recompute it for the same viewer after its inputs change
or the app is republished.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import threading
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, cast

from fastapi import Request, Response
from prometheus_client import Counter
from pydantic import BaseModel
from sqlalchemy import text
from sqlmodel import Session
from starlette.background import BackgroundTask, BackgroundTasks

from backend.api.ontology.read_cache import accepts_gzip_header
from backend.api.public_apps import viewer_read_specs
from backend.api.public_apps.scope import PublicAppRequest
from backend.api.public_apps.type_limits import released_types
from backend.config import settings
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.modules.ontology.read_cache import store
from backend.modules.ontology.read_cache.identity import etag_matches, gzip_etag

_OUTCOMES = Counter(
    "lodge_public_app_read_cache_total",
    "Hosted-app ontology reads by how the viewer read cache treated them.",
    labelnames=("read", "outcome"),
)

#: Every table a cached read or the row-level security policing it consults.
#: ``test_public_app_read_cache_inputs`` captures the statements each cached read
#: issues and fails when one reads a table missing here; the journal triggers
#: (migration 0907) and ``lodge_public_app_read_inputs_journaled`` cover each one.
READ_INPUTS: tuple[str, ...] = tuple(
    sorted(
        {
            # Records and their graph.
            "public.entities",
            "public.entity_profiles",
            "public.entity_search_terms",
            "public.entity_tombstones",
            "public.asset_avatars",
            "public.ontology_property_values",
            "public.ontology_property_definitions",
            "public.entity_type_definitions",
            "public.relationship_type_definitions",
            "public.entity_relationships",
            "public.entity_graph_revisions",
            "public.entity_graph_revision_memberships",
            "public.entity_graph_effective_memberships",
            "public.entity_graph_effective_membership_completions",
            "public.project_branches",
            "public.project_branch_changes",
            "public.project_main_members",
            "public.tabular_relationship_bundles",
            "public.tabular_ontology_mappings",
            "public.entity_tabular_contributions",
            "public.tabular_relationship_assertions",
            "public.ontology_projection_runs",
            # Operations.
            "public.ontology_operation_type_definitions",
            "public.ontology_object_states",
            "public.ontology_operation_runs",
            # Record and field access, and who holds what.
            "public.access_rules",
            "public.access_tuples",
            "public.access_dimensions",
            "public.access_keys",
            "public.access_principal_grants",
            "public.principal_visible_tuples",
            "public.access_principal_links",
            "public.access_requirement_contributions",
            "public.entity_restricted_properties",
            "public.access_column_requirements",
            "lodge_private.access_record_holds",
            "lodge_private.property_rule_contributions",
            "lodge_private.operation_rule_contributions",
            "lodge_private.bundled_relationship_access",
            "lodge_private.asset_access_instances",
            "public.project_members",
            "public.project_group_members",
            "public.role_definitions",
            "public.tenant_role_grants",
            "public.group_members",
            "public.groups",
            "public.users",
            "public.service_accounts",
            "public.guests",
            "public.projects",
            "public.tenants",
            # The publication and what it may read.
            "public.public_app_publications",
            "public.public_app_access_policies",
            "public.publication_source_projects",
            "public.app_workspaces",
        }
    )
)

#: A profile's freshness (status, source fingerprint, ``materialized_at``,
#: ``last_source_at``): the journal facet migration 0911 writes when only those
#: columns change. Only the full entity page attaches profiles, so only it reads them.
PROFILE_FRESHNESS = "public.entity_profiles#freshness"
#: Journal facets a read observes beyond ``READ_INPUTS``.
_READ_FACETS: dict[str, tuple[str, ...]] = {"public_app_page_entities": (PROFILE_FRESHNESS,)}

_FENCE = text("SELECT public.lodge_public_app_read_fence(:project, CAST(:inputs AS text[]))")
_JOURNALED = text("SELECT public.lodge_public_app_read_inputs_journaled(CAST(:inputs AS text[]))")
#: The journal triggers change only by DDL, so a process asks once a minute.
_JOURNAL_CHECK_SECONDS = 60.0
_journal_checked_at = -_JOURNAL_CHECK_SECONDS
_journal_ready = False
_journal_lock = threading.Lock()


def read_inputs(read: str) -> tuple[str, ...]:
    """The journal inputs ``read``'s version is taken over."""

    return READ_INPUTS + _READ_FACETS.get(read, ())


def journal_ready(session: Session) -> bool:
    """Whether every input is journaled; asked at most once a minute per process."""

    global _journal_checked_at, _journal_ready
    now = time.monotonic()
    with _journal_lock:
        if now - _journal_checked_at < _JOURNAL_CHECK_SECONDS:
            return _journal_ready
    ready = bool(session.execute(_JOURNALED, {"inputs": list(READ_INPUTS)}).scalar_one())
    with _journal_lock:
        _journal_ready, _journal_checked_at = ready, now
    return ready


def read_fence(session: Session, project_id: uuid.UUID, read: str) -> str | None:
    """The version ``read`` of ``project_id`` is computed at, or ``None`` to compute each time."""

    if not journal_ready(session):
        return None
    fence = session.execute(_FENCE, {"project": project_id, "inputs": list(read_inputs(read))})
    return cast(str | None, fence.scalar_one())


def _jsonable(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json", by_alias=True)
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return str(value)


def request_params(call: Mapping[str, Any]) -> dict[str, Any]:
    """The handler arguments that shape the response, as JSON.

    The request object and the principal are left out: the principal enters the
    identity separately, and nothing else of the request reaches the response.
    """

    return {
        name: _jsonable(value)
        for name, value in sorted(call.items())
        if not isinstance(value, (Request, AuthUser))
    }


def viewer_key(app: PublicAppRequest) -> dict[str, Any]:
    """Every field of the principal the handlers run as, serialization exclusions included.

    Row-level security and every check a handler makes see only this principal,
    so two requests share an entry only when it is the same principal.
    """

    principal = app.principal
    return {
        name: _jsonable(getattr(principal, name)) for name in sorted(type(principal).model_fields)
    }


def read_identity(
    app: PublicAppRequest, *, read: str, project_id: uuid.UUID, params: Mapping[str, Any]
) -> str:
    canonical = json.dumps(
        {
            "format": "public-app-read-v1",
            # Response shaping lives in many handlers; a deploy starts a new cache.
            "build": settings.git_sha,
            "publication": str(app.scope.publication_id),
            "revision": app.scope.revision,
            "tenant": str(app.scope.tenant_id) if app.scope.tenant_id else None,
            "sources": sorted(str(source) for source in app.scope.source_project_ids),
            "project": str(project_id),
            "branch": str(current_project_branch_id() or ""),
            "read": read,
            "viewer": viewer_key(app),
            # What an open link's visitors are limited to shapes their answers.
            "types": sorted(released) if (released := released_types(app)) is not None else None,
            "params": params,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


@dataclass
class ViewerRead:
    """One request's place in the cache: where its bytes live and at what version."""

    read: str
    identity: str
    fence: str
    spec: dict[str, Any]


def open_read(
    session: Session | None,
    app: PublicAppRequest,
    *,
    read: str,
    call: Mapping[str, Any],
    project_id: uuid.UUID,
    fences: dict[tuple[uuid.UUID, str], str | None] | None = None,
) -> ViewerRead | None:
    """The cache place of an admitted request, or ``None`` when it must be computed.

    Runs inside the publication's read scope, after authentication and admission.
    ``fences`` lets one warm run take each project's version once per read kind
    (``session`` may then be ``None``); a version taken before a computation can
    only label it older, never newer.
    """

    if not settings.read_cache_enabled or app.viewing is not None:
        return None
    fences = {} if fences is None else fences
    key = (project_id, read)
    if key not in fences:
        if session is None:
            raise ValueError("a session is needed for a version not yet taken")
        fences[key] = read_fence(session, project_id, read)
    fence = fences[key]
    if fence is None:
        _OUTCOMES.labels(read, UNCACHEABLE).inc()
        return None
    params = request_params(call)
    return ViewerRead(
        read=read,
        identity=read_identity(app, read=read, project_id=project_id, params=params),
        fence=fence,
        spec={
            "read": read,
            "publication_id": str(app.scope.publication_id),
            "project_id": str(project_id),
            "viewer": warm_viewer(app),
            "params": params,
        },
    )


def warm_viewer(app: PublicAppRequest) -> dict[str, Any] | None:
    """Who a warm recomputation reads as: the same principal, never anyone wider."""

    viewer = app.viewer
    if viewer is None:
        return None
    return {
        "user_id": str(viewer.user_id) if viewer.user_id else None,
        "guest_id": str(viewer.guest_id) if viewer.guest_id else None,
        "display_name": viewer.display_name,
        "subject_hash": viewer.subject_hash,
        "method": viewer.method,
    }


HIT = "hit"
MISS = "miss"
UNCACHEABLE = "uncacheable"


def with_outcome(response: Any, outcome: str) -> Any:
    """Name how the viewer read cache served ``response`` (``Server-Timing: pubread``).

    Visible per read in the browser's network panel and resource timing, so a
    load can be checked for hits without server access.
    """

    if isinstance(response, Response):
        response.headers.append("Server-Timing", f'pubread;desc="{outcome}"')
    return response


def cached_response(entry: ViewerRead, request: Request) -> Response | None:
    """The stored response of ``entry`` at its fence, or a 304; ``None`` on a miss."""

    stored = store.read_entry(entry.identity, entry.fence)
    if stored is None:
        _OUTCOMES.labels(entry.read, MISS).inc()
        return None
    _OUTCOMES.labels(entry.read, HIT).inc()
    background = (
        BackgroundTask(viewer_read_specs.record_use, entry.identity, entry.spec)
        if store.touch_due(entry.identity)
        else None
    )
    media_type = str(stored.details.get("media_type") or "application/json")
    if etag_matches(request.headers.get("if-none-match"), stored.etag):
        response = Response(status_code=304, headers={"ETag": stored.etag}, background=background)
    elif accepts_gzip_header(request.headers.get("accept-encoding", "")):
        response = Response(
            content=stored.gzip_body,
            media_type=media_type,
            headers={"ETag": gzip_etag(stored.etag), "Content-Encoding": "gzip"},
            background=background,
        )
    else:
        response = Response(
            content=stored.body(),
            media_type=media_type,
            headers={"ETag": stored.etag},
            background=background,
        )
    return with_outcome(response, HIT)


def storable_body(response: Response) -> bytes | None:
    """The bytes of a complete, unencoded 200 response; ``None`` for anything else."""

    if response.status_code != 200 or "content-encoding" in response.headers:
        return None
    body = getattr(response, "body", None)
    if not isinstance(body, (bytes, bytearray, memoryview)) or "etag" not in response.headers:
        return None
    return bytes(body)


def store_after_response(entry: ViewerRead, response: Response) -> Response:
    """Attach the store of ``response`` to run after it is sent."""

    body = storable_body(response)
    if body is None:
        return response
    tasks = BackgroundTasks()
    if response.background is not None:
        tasks.add_task(response.background)
    tasks.add_task(store_body, entry, body, response.headers["etag"], response.media_type)
    response.background = tasks
    return response


def store_body(entry: ViewerRead, body: bytes, etag: str, media_type: str | None) -> bool:
    """Store ``body`` at the entry's fence and remember how to warm it."""

    stored = store.write_entry(
        identity=entry.identity,
        fence=entry.fence,
        etag=etag,
        details={"surface": f"public-app:{entry.read}", "media_type": media_type},
        gzip_body=store.compress(body),
        recent=True,
    )
    if stored:
        viewer_read_specs.record_use(entry.identity, entry.spec)
    return stored


def endpoint_parameters(endpoint: Any) -> Mapping[str, inspect.Parameter]:
    return inspect.signature(endpoint, eval_str=True).parameters


__all__ = [
    "HIT",
    "MISS",
    "PROFILE_FRESHNESS",
    "READ_INPUTS",
    "UNCACHEABLE",
    "ViewerRead",
    "cached_response",
    "endpoint_parameters",
    "journal_ready",
    "open_read",
    "read_fence",
    "read_inputs",
    "request_params",
    "storable_body",
    "store_after_response",
    "store_body",
    "with_outcome",
]
