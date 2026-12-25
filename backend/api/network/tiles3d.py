"""Server-side 3D Tiles proxy for the geographic pane's buildings.

The invariant is the one ``basemap.py`` states and it is the reason this module
exists at all: an analyst's browser never fetches from a tile host. A building
tileset traces the viewport at street scale, which on a facilities map is a
sharper statement of the question being asked than a raster basemap is. Read
that module's docstring first; every guard here is the same guard, and the
comments below are about what a 3D tileset adds rather than what the two share.

WHAT A 3D TILESET ADDS: THE DOCUMENT DECIDES THE NEXT REQUEST
-------------------------------------------------------------
A raster tile is addressed by arithmetic. ``z``/``x``/``y`` are range-checked
integers, and the proxy composes the upstream URL itself, so no byte the source
returned ever influences what is fetched next.

A 3D tileset is the opposite. ``tileset.json`` is a tree of nodes whose
``content.uri`` values name the next request, those children may themselves be
tilesets naming further children, and in the ordinary case the CLIENT resolves
each one against the document's own base. Forwarding that document unchanged
would mean the browser fetching from the tile host on the second request, which
is the whole disclosure the proxy exists to prevent -- and forwarding it while
fetching the URIs ourselves would make this an open proxy that any remote
document can aim wherever it likes.

So the server walks the document depth first and REWRITES every content URI:

1. resolve the raw uri against the UPSTREAM base of the tileset it was found
   in, exactly as a client would have;
2. refuse unless the resolved URL is https, on the configured host and port,
   and still under the configured directory prefix after
   ``posixpath.normpath``. The prefix test is on the RESOLVED url, never on the
   raw uri text: ``a/../../../etc/x.b3dm`` reads as being under the prefix and
   is three levels above it, and ``//elsewhere.example/x.b3dm`` is a string
   that looks relative and resolves to another host;
3. re-emit as the relative remainder under this proxy -- ``/content/`` for
   tile bytes, ``/tileset/`` for a nested ``.json`` so the next level recurses
   through here too. A nested tileset sent to ``/content/`` would reach the
   browser as opaque bytes, be parsed there, and have every uri inside it
   resolved against the tile host: a one-level rewrite is worth nothing;
4. a uri that fails any of that is REMOVED from the document rather than left
   pointing upstream. 3D Tiles draws a node without content as a pure bounding
   volume, so the cost is a missing building, never a request to a host.

There are no signed URLs anywhere in this design, and none are needed: deck.gl
passes ``loadOptions.fetch`` through ``Tileset3D`` to every child content load,
not only to the root, so the browser's cookie and the project/branch headers
ride on every request the same way they do on a basemap tile. That was verified
against the installed ``@loaders.gl/tiles`` rather than assumed -- see
``frontend/src/modules/network-analysis/geo/geoTiles3d.ts``.

WHY CESIUM ION AND GOOGLE PHOTOREALISTIC 3D TILES ARE OUT OF SCOPE
------------------------------------------------------------------
Deliberately, and not as a gap to be filled later. Both answer a root request
with absolute URLs on per-asset hosts carrying expiring signatures in the query
string. That breaks the two things this route family is built on at once: the
host is not knowable at configuration time, so it cannot be placed in a
project's egress allowlist, and the child URIs cannot be re-derived from a
configured prefix because the signature is not ours to mint. Serving them would
mean either forwarding a query the proxy does not understand -- which is how a
"self-hosted only" proxy quietly starts proxying somebody else's asset host --
or handing the browser a signed absolute URL, which abandons the invariant
outright. A deployment that wants photorealistic context converts it into a
self-hosted set like any other source.

ONTOLOGY LINKING
----------------
Because the conversion pipeline is ours, entity keys are injected into the
3D Tiles batch table at conversion time and declared per set (see
``config_tiles3d.parse_tiles3d_entity_key``). ``/entity/`` resolves a business
key to an entity id server side, because the client has no index over entity
properties and must not be handed one. The resolution is per-tile, not per
feature, and the reason is a property of deck.gl rather than a choice made
here -- it is written out in full on ``geoTiles3d.ts``.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import pathlib
import re
import struct
import time
import uuid
from collections import OrderedDict
from functools import lru_cache
from typing import Literal, Optional
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Path, Request, Response, status
from lodge_egress import EgressError, UpstreamStatusError, fetch_public_url
from pydantic import BaseModel

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.config import settings
from backend.config.tiles3d import (
    TILES3D_CONTENT_SUFFIXES,
    TILES3D_ROOT_ENV_PREFIX,
    TILES3D_TILESET_SUFFIX,
    Tiles3DConfigError,
    Tiles3DUriError,
    parse_tiles3d_entity_key,
    rewrite_tileset_uris,
    tiles3d_env_suffix,
    tiles3d_root_relative_path,
    tiles3d_upstream_url,
    validate_tiles3d_root_url,
)
from backend.core.auth.base import AuthUser
from backend.core.sandbox.egress_policy import project_egress_allowlist
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.object_storage.base import ObjectNotFoundError, ObjectStorageBackend
from backend.modules.object_storage.factory import get_object_storage
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.ontology.property_values.entity_lookup import resolve_entity_property_key
from backend.modules.permissions.data_access.public_embed import public_embed_denials

logger = logging.getLogger(__name__)

router = APIRouter()

# Upper bound on one tileset document. A tileset.json is a tree of bounding
# volumes and URIs; four megabytes is already tens of thousands of nodes, and
# the walk below has to hold the parsed form in memory while it rewrites it.
MAX_TILES3D_TILESET_BYTES = 4 * 1024 * 1024
# Upper bound on one content tile. A b3dm holding a city block of textured
# geometry runs to a few megabytes; sixteen is generous for a converted set and
# still a hard ceiling on what one request can pull into the process.
MAX_TILES3D_CONTENT_BYTES = 16 * 1024 * 1024
TILES3D_FETCH_TIMEOUT_SECONDS = 15.0

# Nodes the rewrite walk will visit before refusing the document outright. A
# tileset comes from a third party, and a self-referential or absurdly wide one
# is otherwise an unbounded loop inside a request holding a fetch slot. The cap
# FAILS CLOSED -- see ``rewrite_tileset_uris`` -- because a half-rewritten
# document is worse than none: the half that is not rewritten names a tile host.
MAX_TILES3D_TILESET_NODES = 20_000
# How deep the document is SERVED. Twelve levels of a quadtree is a whole city
# at building resolution; past that a converter is emitting a pathological tree
# rather than more detail. Content below the cap is stripped, and the walk still
# descends past it so that nothing below is left holding an upstream uri.
MAX_TILES3D_TILESET_DEPTH = 12

# Cached objects per project, direct-mapped exactly as the basemap's disk tier
# is, and sized down from it because a 3D set is far fewer, far larger objects:
# 1024 slots at the 16 MB content cap is a worst case of 16 GB per project and
# in practice a few hundred megabytes at real tile sizes. The reasoning for a
# fixed slot count with no index, no TTL and no sweep is on ``basemap.py``.
TILES3D_CACHE_SLOTS = 1024
# Bytes of tileset and content held in the process in front of the disk tier.
# 96 MB is roughly one loaded neighbourhood; past that the least recently
# served object is dropped and costs one local read.
TILES3D_MEMORY_CACHE_BYTES = 96 * 1024 * 1024
# Disk writes allowed in flight. Lower than the basemap's because each one may
# hold up to 16 MB of content until it completes.
TILES3D_MAX_PENDING_CACHE_WRITES = 8

# Per-project fetch budget in a shared Redis minute bucket. Far below the
# basemap's 600 because the objects are two orders of magnitude larger: 120 a
# minute at the content cap is already 1.9 GB/minute of upstream transfer, and
# a 3D pane in normal use asks for a few dozen tiles per camera move.
TILES3D_OBJECTS_PER_MINUTE = 120
_RATE_LIMIT_BUCKET_TTL_SECONDS = 70
# Its own namespace, so a pane drawing buildings cannot spend the basemap's
# budget and blank the map underneath the very thing it is drawing.
_RATE_LIMIT_NAMESPACE = "lodge:ratelimit:tiles3d"
# Simultaneous upstream fetches across the process. Its own semaphore for the
# same reason it is its own bucket, and smaller than the basemap's: these are
# multi-megabyte transfers, so twelve in flight is a memory figure as much as a
# concurrency one. The frontend's ``maxRequests`` is matched to this.
TILES3D_MAX_CONCURRENT_FETCHES = 6

_DEFAULT_TILES3D_USER_AGENT = "Lodge/1.0 3d tiles proxy (+https://joinlodge.com)"
TILES3D_USER_AGENT = (
    os.environ.get("LODGE_TILES3D_USER_AGENT", "").strip() or _DEFAULT_TILES3D_USER_AGENT
)

# How long a terminal upstream status is remembered. Same reasoning as the
# basemap's missing-tile memory: a converted set with holes in it answers 404
# for every hole, and refetching those on every camera move spends the budget
# the visible tiles are queued behind.
TILES3D_MISSING_TTL_SECONDS = 600.0
TILES3D_MISSING_ENTRIES = 4096

_ALLOWLIST_CACHE_TTL_SECONDS = 60.0
_ALLOWLIST_EMPTY_CACHE_TTL_SECONDS = 5.0
_ALLOWLIST_CACHE_MAX_PROJECTS = 4096

_SET_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_SOURCE_TOKEN_RE = re.compile(r"^[0-9a-f]{16}$")

# EXPLICIT, never a prefix test. ``application/`` covers
# ``application/javascript``, and these bytes are served from this API's own
# origin.
_ALLOWED_TILESET_CONTENT_TYPES = frozenset({"application/json"})
# What a converted content tile is served as in practice. ``model/gltf-binary``
# and ``application/gltf-buffer`` are the registered glb types; b3dm, pnts and
# cmpt have no registered type and every host serves them as octet-stream.
_ALLOWED_CONTENT_CONTENT_TYPES = frozenset(
    {"application/octet-stream", "model/gltf-binary", "application/gltf-buffer"}
)

# Its own magic, so a blob written by the basemap's tier can never be read as a
# tileset and vice versa even if the two ever share a root.
_CACHE_MAGIC = b"LODGE3D1"
_CACHE_ETAG_BYTES = 64

# Bound on the batch-table key a pick may ask to resolve. A key is a site code
# or an entity id, and the value arrives from a document the proxy fetched, so
# it is bounded before it reaches a query.
MAX_TILES3D_ENTITY_KEY_CHARS = 256

_allowlist_cache: "OrderedDict[uuid.UUID, tuple[float, frozenset[str]]]" = OrderedDict()
_allowlist_lock = asyncio.Lock()
# Least-recently-served first. Touched only from the event loop between awaits,
# so it needs no lock -- the same discipline ``basemap.py`` documents.
_memory_cache: "OrderedDict[str, tuple[bytes, str]]" = OrderedDict()
_memory_cache_bytes = 0
_missing_objects: "OrderedDict[str, float]" = OrderedDict()
_pending_durable_writes: "set[asyncio.Task[None]]" = set()
_fetch_semaphore = asyncio.Semaphore(TILES3D_MAX_CONCURRENT_FETCHES)


class Tiles3DEntityKey(BaseModel):
    """How a batch-table value becomes a Lodge entity.

    ``kind`` is ``entity_id`` when the value IS the id, in which case the pane
    selects it without a round trip, or ``property`` when it is a business key
    that ``/entity/`` resolves against a declared type.
    """

    kind: Literal["entity_id", "property"]
    batch_property: str
    entity_type: Optional[str] = None
    property_name: Optional[str] = None


class Tiles3DConfig(BaseModel):
    """What the pane needs before it can ask for a tileset.

    ``source`` is the token naming the resolved root URL and is None exactly
    when ``reason`` says why nothing can be served. ``root`` is the remainder
    that addresses the root tileset through the proxy.
    """

    set: str
    source: Optional[str]
    reason: Optional[Literal["not_configured", "not_permitted"]]
    detail: Optional[str]
    root: Optional[str]
    entity_key: Optional[Tiles3DEntityKey]


class Tiles3DEntityMatch(BaseModel):
    """The entity a picked building's key resolves to, or None."""

    entity_id: Optional[str]


def _source_token(root_url: str) -> str:
    """Short stable name for a resolved root tileset URL.

    KEYED under the deployment secret for the reason ``basemap._source_token``
    sets out: every viewer is handed this token, and an unkeyed digest of a
    URL would be an offline confirmation oracle for a candidate URL.
    """

    return hmac.new(
        settings.secret_key.encode("utf-8"),
        root_url.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()[:16]


@router.get("/tiles3d/{project_id}/{set_id}/config", response_model=Tiles3DConfig)
async def get_tiles3d_config(
    response: Response,
    project_id: uuid.UUID,
    set_id: str = Path(..., max_length=32),
    user: AuthUser = Depends(get_current_user),
) -> Tiles3DConfig:
    """Name the 3D tile set this project's pane should draw, if any.

    An unusable configuration is a reason rather than an error status, exactly
    as the basemap's is: a deployment with no building set configured is the
    DEFAULT and is not broken. The pane draws no 3D layer and says so in its
    notices, which is the same stance it takes to a missing basemap -- a
    legitimate state, stated, rather than an error the operator cannot act on.
    """

    if not _SET_RE.match(set_id):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="unknown 3D tile set",
        )

    def authorize() -> None:
        """Prove the caller may read this project.

        The same two proofs the tileset and content routes make, inline for the
        same reason: they belong at the route boundary and are read from this
        function's own source by the API surface contract.
        """

        with get_session() as session:
            verify_project_capability(session, project_id, user, "ontology.data.read")
            verify_project_export_controls(
                session,
                project_id,
                user,
                operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
            )
            if session.get(Project, project_id) is None:
                raise HTTPException(status_code=404, detail="Project not found")

    await asyncio.to_thread(authorize)

    # Never cached: this is the response that tells a client its tiles are
    # stale, so a cached copy puts it one configuration change behind.
    response.headers["Cache-Control"] = "no-store"

    try:
        root_url = _tiles3d_root_url(set_id)
        host, _prefix = validate_tiles3d_root_url(root_url)
    except Tiles3DConfigError as exc:
        return Tiles3DConfig(
            set=set_id,
            source=None,
            reason="not_configured",
            detail=str(exc),
            root=None,
            entity_key=None,
        )

    allowlist = await _cached_project_allowlist(project_id)
    if host.lower().rstrip(".") not in allowlist:
        # The reason code, not the host: which third-party host a deployment is
        # configured against is topology, and this response is readable by the
        # lowest authority that holds ``ontology.data.read``. The operator who can act on it
        # reads the log line, which does name the host.
        _log_host_not_allowlisted(project_id, host)
        return Tiles3DConfig(
            set=set_id,
            source=None,
            reason="not_permitted",
            detail=(
                "the configured 3D tiles host is not in this project's egress "
                "allowlist; an operator must add it before buildings are served"
            ),
            root=None,
            entity_key=None,
        )

    return Tiles3DConfig(
        set=set_id,
        source=_source_token(root_url),
        reason=None,
        detail=None,
        root=tiles3d_root_relative_path(root_url),
        entity_key=_entity_key_for_set(set_id),
    )


@router.get("/tiles3d/{project_id}/{set_id}/{source}/tileset/{path:path}")
async def get_tiles3d_tileset(
    request: Request,
    project_id: uuid.UUID,
    set_id: str = Path(..., max_length=32),
    source: str = Path(..., max_length=16),
    path: str = Path(..., max_length=1024),
    if_none_match: Optional[str] = Header(default=None, alias="If-None-Match"),
    user: AuthUser = Depends(get_current_user),
) -> Response:
    """Proxy one tileset document, with every child URI rewritten.

    The rewriting is the security core of this module and is described in full
    in its docstring. What matters at this boundary: the document returned here
    contains no string naming a tile host, nested tilesets are addressed back
    through THIS route so the recursion stays server side, and a child URI that
    resolves off-host or outside the configured directory is removed rather
    than forwarded.

    Returns 410 when the token no longer names the configured root, so a pane
    open across a configuration change reloads instead of mixing two sets.
    Returns 409 when the deployment configures no set, which is the default.
    """

    _check_path_segments(set_id=set_id, source=source)

    def authorize() -> str:
        """Prove the caller may read this project, and name its storage scope.

        Written out here rather than shared with the sibling routes, because
        the API surface contract reads these proofs from the source of the
        function that answers the request: a proof made one call deep is a
        proof this boundary cannot be shown to make. It also runs on EVERY
        request, cache hit or not -- project access can be revoked mid-session,
        and a proxy that serves a cached tileset to a caller it did not just
        authorise serves it to a removed member.
        """

        with get_session() as session:
            verify_project_capability(session, project_id, user, "ontology.data.read")
            verify_project_export_controls(
                session,
                project_id,
                user,
                operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
            )
            project = session.get(Project, project_id)
            if project is None:
                raise HTTPException(status_code=404, detail="Project not found")
            return str(project.tenant_id) if project.tenant_id else "global"

    tenant_token = await asyncio.to_thread(authorize)
    host, prefix, base_port = await _resolve_set(
        project_id=project_id, set_id=set_id, source=source
    )
    if not path.lower().endswith(TILES3D_TILESET_SUFFIX):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"a tileset path must end in {TILES3D_TILESET_SUFFIX}",
        )

    # Where THIS response's children must be addressed. Derived from the
    # request's own path rather than from a hardcoded prefix, so the rewritten
    # URIs are correct under whatever prefix the API is mounted at.
    proxy_base = _proxy_base(request, suffix=f"/tileset/{path}")
    upstream = _upstream_url(host=host, prefix=prefix, port=base_port, remainder=path)

    # The proxy base is part of the identity because it is EMBEDDED in the
    # cached bytes: the same upstream document rewritten for two projects is
    # two different documents, and serving one under the other's key would hand
    # a project URIs pointing into another project's route.
    identity = f"{source}/tileset/{path}|{proxy_base}"
    cached = await _cached_object(
        tenant_token=tenant_token, project_id=project_id, identity=identity
    )
    if cached is None:
        body = await _fetch_upstream(
            project_id=project_id,
            url=upstream,
            max_bytes=MAX_TILES3D_TILESET_BYTES,
            allowed_content_types=_ALLOWED_TILESET_CONTENT_TYPES,
            identity=identity,
            tenant_token=tenant_token,
            what="tileset",
        )
        try:
            document = json.loads(body)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="the 3D tiles source returned a document that is not JSON",
            ) from exc
        if not isinstance(document, dict):
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="the 3D tiles source returned a document that is not a tileset",
            )
        try:
            reasons = rewrite_tileset_uris(
                document,
                base_url=upstream,
                host=host,
                prefix=prefix,
                proxy_base=proxy_base,
                max_nodes=MAX_TILES3D_TILESET_NODES,
                max_depth=MAX_TILES3D_TILESET_DEPTH,
            )
        except Tiles3DUriError as exc:
            # The walk refuses the whole document rather than emitting a
            # partially rewritten one. There is no safe partial answer here.
            logger.warning("3D tileset refused for project %s: %s", project_id, exc)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="the 3D tiles source returned a tileset this proxy will not serve",
            ) from exc
        if reasons:
            # Once, with a count. Per node this is one log line per building on
            # a bad set, which buries everything else in the log.
            logger.info(
                "3D tileset for project %s dropped %d content uris; first: %s",
                project_id,
                len(reasons),
                reasons[0],
            )
        payload = json.dumps(document, separators=(",", ":")).encode("utf-8")
        etag = hashlib.sha256(payload).hexdigest()
        _remember_object(_memory_key(tenant_token, project_id, identity), (payload, etag))
        _schedule_durable_write(
            _cache_key(tenant_token=tenant_token, project_id=project_id, identity=identity),
            identity,
            etag,
            payload,
        )
    else:
        payload, etag = cached

    return _binary_response(
        payload=payload,
        etag=etag,
        media_type="application/json",
        if_none_match=if_none_match,
    )


@router.get("/tiles3d/{project_id}/{set_id}/{source}/content/{path:path}")
async def get_tiles3d_content(
    project_id: uuid.UUID,
    set_id: str = Path(..., max_length=32),
    source: str = Path(..., max_length=16),
    path: str = Path(..., max_length=1024),
    if_none_match: Optional[str] = Header(default=None, alias="If-None-Match"),
    user: AuthUser = Depends(get_current_user),
) -> Response:
    """Proxy the bytes of one tile: b3dm, pnts, cmpt, i3dm or glb.

    The path arrives from the CLIENT, so it is re-resolved and re-checked
    against the configured host and directory prefix exactly as the rewriting
    checked it on the way out. Nothing is trusted because this proxy emitted it
    a moment ago: a remainder has had every opportunity to acquire a ``..``
    between the two requests, and ``tiles3d_upstream_url`` normalises before it
    compares for that reason.

    The suffix allowlist is the last mile of the open-proxy guard. Host and
    directory already bound which tree may be read; this bounds which files in
    that tree, so a set configured against a bucket that also holds a
    deployment manifest cannot be used to read it.
    """

    _check_path_segments(set_id=set_id, source=source)

    def authorize() -> str:
        """Prove the caller may read this project, and name its storage scope.

        Written out here rather than shared, for the reason the tileset route
        states: the API surface contract reads these proofs from the source of
        the function that answers the request.
        """

        with get_session() as session:
            verify_project_capability(session, project_id, user, "ontology.data.read")
            verify_project_export_controls(
                session,
                project_id,
                user,
                operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
            )
            project = session.get(Project, project_id)
            if project is None:
                raise HTTPException(status_code=404, detail="Project not found")
            return str(project.tenant_id) if project.tenant_id else "global"

    tenant_token = await asyncio.to_thread(authorize)
    host, prefix, base_port = await _resolve_set(
        project_id=project_id, set_id=set_id, source=source
    )
    if not path.lower().endswith(TILES3D_CONTENT_SUFFIXES):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="that is not a 3D tiles content path",
        )

    upstream = _upstream_url(host=host, prefix=prefix, port=base_port, remainder=path)
    # No proxy base in the identity: content bytes are opaque and carry no
    # rewritten URIs, so the same upstream object is the same bytes for every
    # project that may read it.
    identity = f"{source}/content/{path}"
    cached = await _cached_object(
        tenant_token=tenant_token, project_id=project_id, identity=identity
    )
    if cached is None:
        payload = await _fetch_upstream(
            project_id=project_id,
            url=upstream,
            max_bytes=MAX_TILES3D_CONTENT_BYTES,
            allowed_content_types=_ALLOWED_CONTENT_CONTENT_TYPES,
            identity=identity,
            tenant_token=tenant_token,
            what="content",
        )
        etag = hashlib.sha256(payload).hexdigest()
        _remember_object(_memory_key(tenant_token, project_id, identity), (payload, etag))
        _schedule_durable_write(
            _cache_key(tenant_token=tenant_token, project_id=project_id, identity=identity),
            identity,
            etag,
            payload,
        )
    else:
        payload, etag = cached

    return _binary_response(
        payload=payload,
        etag=etag,
        media_type="application/octet-stream",
        if_none_match=if_none_match,
    )


@router.get("/tiles3d/{project_id}/{set_id}/{source}/entity/{key:path}")
async def resolve_tiles3d_entity(
    project_id: uuid.UUID,
    set_id: str = Path(..., max_length=32),
    source: str = Path(..., max_length=16),
    key: str = Path(..., max_length=MAX_TILES3D_ENTITY_KEY_CHARS),
    user: AuthUser = Depends(get_current_user),
) -> Tiles3DEntityMatch:
    """Resolve a picked building's batch-table key to a Lodge entity id.

    Only reachable for a set whose declaration is the ``property`` kind: an
    ``entity_id`` declaration needs no round trip and the pane makes none, and
    an unconfigured set has no key to resolve. Both answer 409, because both
    are configuration states rather than failures.

    The lookup is server side because the client has no index over entity
    properties and must not be handed one -- a route that returned candidates
    for a partial key would be an entity-property enumeration surface for the
    lowest authority holding ``ontology.data.read``. This one takes an EXACT key and answers
    with an id or nothing.

    Ambiguity answers nothing rather than guessing. Two entities sharing a site
    code is a data problem the operator has to see; silently selecting the
    lower id would hide it behind a building that selects the wrong facility.
    """

    _check_path_segments(set_id=set_id, source=source)

    def authorize() -> None:
        """Prove the caller may read this project.

        Written out here rather than shared, for the reason the tileset route
        states: the API surface contract reads these proofs from the source of
        the function that answers the request.
        """

        with get_session() as session:
            verify_project_capability(session, project_id, user, "ontology.data.read")
            verify_project_export_controls(
                session,
                project_id,
                user,
                operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
            )
            if session.get(Project, project_id) is None:
                raise HTTPException(status_code=404, detail="Project not found")

    await asyncio.to_thread(authorize)
    # Resolved even though nothing here fetches: the source token has to be
    # checked against the CURRENT configuration, or a pane held open across a
    # set change would keep resolving picks against a set the deployment no
    # longer serves, and the host allowlist is what says this project may be
    # told anything about that set at all.
    await _resolve_set(project_id=project_id, set_id=set_id, source=source)
    declaration = _entity_key_for_set(set_id)
    if declaration is None or declaration.kind != "property":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="this 3D tile set declares no property-resolved entity key",
        )
    lookup = key.strip()
    if not lookup:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="an entity key must not be empty",
        )

    entity_type = declaration.entity_type or ""
    property_name = declaration.property_name or ""

    def resolve() -> Optional[str]:
        with get_session() as session:
            match = resolve_entity_property_key(
                session,
                project_id=project_id,
                entity_type=entity_type,
                property_name=property_name,
                value=lookup,
            )
            if match is None:
                return None
            # A public app may name the entity only when embed admits both the
            # record and the key property its id was resolved through; no-op
            # outside public disclosure.
            refused = public_embed_denials(
                session, project_id, AssetKind.ENTITY, [uuid.UUID(match)]
            ).get(uuid.UUID(match), frozenset())
            if "" in refused or property_name in refused:
                return None
            return match

    entity_id = await asyncio.to_thread(resolve)
    return Tiles3DEntityMatch(entity_id=entity_id)


# ---------------------------------------------------------------------------
# Authorisation and configuration
# ---------------------------------------------------------------------------


def _check_path_segments(*, set_id: str, source: str) -> None:
    """Reject a malformed set id or source token before anything else runs.

    Cheapest rejection first, and neither is a question about this project: a
    set id that cannot name a variable and a token that is not sixteen hex
    characters are answered without touching the database.
    """

    if not _SET_RE.match(set_id):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="unknown 3D tile set",
        )
    if not _SOURCE_TOKEN_RE.match(source):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="malformed 3D tiles source token",
        )


async def _resolve_set(
    *,
    project_id: uuid.UUID,
    set_id: str,
    source: str,
) -> tuple[str, str, Optional[int]]:
    """Resolve the configured set, or raise the status the pane should see.

    Everything here is CONFIGURATION, deliberately: the caller's authorisation
    is proved at the route boundary by each route itself and is never made one
    call deep, because a proof this function made would be a proof the API
    surface contract could not read out of the route that answers the request.

    Returns the host, the directory prefix every child URI must stay under, and
    the port the configured root names, which is what makes the same-origin
    test below a comparison of host AND port rather than of host alone.
    """

    try:
        root_url = _tiles3d_root_url(set_id)
        host, prefix = validate_tiles3d_root_url(root_url)
    except Tiles3DConfigError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    # Checked before the allowlist: a token naming a set this deployment no
    # longer serves is not a question about the current set's host.
    if source != _source_token(root_url):
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="the 3D tile source changed; reload the 3D tiles configuration",
        )

    allowlist = await _cached_project_allowlist(project_id)
    if host.lower().rstrip(".") not in allowlist:
        _log_host_not_allowlisted(project_id, host)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "the configured 3D tiles host is not in this project's egress "
                "allowlist; an operator must add it before buildings are served"
            ),
        )
    return host, prefix, urlsplit(root_url).port


def _tiles3d_root_url(set_id: str) -> str:
    """The configured root tileset URL for ``set_id``.

    Deployment configuration rather than per-project data, exactly as the
    basemap template is: which host may be reached at all is an infrastructure
    decision, and the per-project authority is the egress allowlist checked
    separately. There is no unsuffixed fallback -- a set names itself, and a
    fallback would serve one set's buildings under another set's name.
    """

    suffix = tiles3d_env_suffix(set_id)
    configured = (settings.tiles3d_root_urls.get(suffix) or "").strip()
    if configured:
        return configured
    raise Tiles3DConfigError(
        f"no 3D tileset is configured for set '{set_id}'; set "
        f"{TILES3D_ROOT_ENV_PREFIX}_{suffix} for this deployment"
    )


def _entity_key_for_set(set_id: str) -> Optional[Tiles3DEntityKey]:
    """The set's entity-key declaration, or None when it has none.

    A set with no declaration draws buildings that are not clickable, which is
    a supported deployment: a context mesh with no ontology behind it is still
    worth looking at. The declaration was validated at config load, so a value
    that fails to parse here is a settings object built by hand in a test; it
    is treated as absent rather than raised, because a malformed declaration
    must not take the buildings down with it.
    """

    declaration = (settings.tiles3d_entity_keys.get(tiles3d_env_suffix(set_id)) or "").strip()
    if not declaration:
        return None
    try:
        parsed = parse_tiles3d_entity_key(declaration)
    except Tiles3DConfigError:
        logger.warning("3D tiles entity key for set %s is malformed; ignoring", set_id)
        return None
    return Tiles3DEntityKey.model_validate(parsed)


def _upstream_url(*, host: str, prefix: str, port: Optional[int], remainder: str) -> str:
    try:
        return tiles3d_upstream_url(host=host, prefix=prefix, port=port, remainder=remainder)
    except Tiles3DUriError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="that tile path is not inside the configured tile set",
        ) from exc


def _proxy_base(request: Request, *, suffix: str) -> str:
    """The URL prefix this set's children must be addressed under.

    Read off the REQUEST rather than composed from a constant, because the API
    is mounted under a prefix that this module does not get to know. The suffix
    that produced this request is removed to leave the per-set base, and a
    mismatch is a 500 rather than a guess: emitting URIs under a base derived
    from a path this function did not recognise would produce a document whose
    children 404 in a way no operator could trace.
    """

    path = request.url.path
    if not path.endswith(suffix):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="3D tiles proxy could not derive its own base path",
        )
    return path[: -len(suffix)]


def _log_host_not_allowlisted(project_id: uuid.UUID, host: str) -> None:
    """Name the refused host where only an operator can read it."""

    logger.info(
        "3D tiles host %s is not in the egress allowlist for project %s",
        host,
        project_id,
    )


async def _cached_project_allowlist(project_id: uuid.UUID) -> frozenset[str]:
    """The project's egress allowlist, reused for a short window."""

    now = time.monotonic()
    async with _allowlist_lock:
        entry = _allowlist_cache.get(project_id)
        if entry is not None and now - entry[0] < _allowlist_ttl(entry[1]):
            _allowlist_cache.move_to_end(project_id)
            return entry[1]
    allowlist = await asyncio.to_thread(project_egress_allowlist, get_session, project_id)
    async with _allowlist_lock:
        _allowlist_cache[project_id] = (now, allowlist)
        _allowlist_cache.move_to_end(project_id)
        while len(_allowlist_cache) > _ALLOWLIST_CACHE_MAX_PROJECTS:
            _allowlist_cache.popitem(last=False)
    return allowlist


def _allowlist_ttl(allowlist: frozenset[str]) -> float:
    """An EMPTY allowlist is cached for far less, because it is ambiguous:
    ``project_egress_allowlist`` returns the empty set both for a project with
    nothing configured and for a lookup that failed."""

    return _ALLOWLIST_CACHE_TTL_SECONDS if allowlist else _ALLOWLIST_EMPTY_CACHE_TTL_SECONDS


# ---------------------------------------------------------------------------
# Upstream fetch
# ---------------------------------------------------------------------------


async def _fetch_upstream(
    *,
    project_id: uuid.UUID,
    url: str,
    max_bytes: int,
    allowed_content_types: frozenset[str],
    identity: str,
    tenant_token: str,
    what: str,
) -> bytes:
    """Fetch one upstream object, or raise the status the pane should see.

    Through ``fetch_public_url`` and nothing else. That guard is what rejects
    private, loopback and link-local peers, re-authorises every redirect hop,
    and checks the CONNECTED PEER rather than a name resolved a moment earlier,
    which is the only thing that stops DNS rebinding. Validating a URL here and
    fetching it with a hand-rolled client is the TOCTOU that guard's own
    docstring warns about.
    """

    memory_key = _memory_key(tenant_token, project_id, identity)
    if _is_known_missing(memory_key):
        raise _missing_response(what)
    await _consume_rate_limit_token(project_id)
    async with _fetch_semaphore:
        try:
            body, content_type = await fetch_public_url(
                url,
                timeout_seconds=TILES3D_FETCH_TIMEOUT_SECONDS,
                max_bytes=max_bytes,
                headers={"User-Agent": TILES3D_USER_AGENT},
                # One host, many multi-megabyte objects in a burst: a fresh TCP
                # and TLS handshake per tile is pure latency. The security
                # reasoning for reuse is on ``egress.fetch``.
                reuse_connections=True,
            )
        except UpstreamStatusError as exc:
            if _is_terminal_upstream_status(exc.status):
                _remember_missing(memory_key)
                raise _missing_response(what) from exc
            logger.warning(
                "3D tiles %s fetch failed for project %s: upstream %s",
                what,
                project_id,
                exc.status,
            )
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"the 3D tiles {what} could not be fetched",
            ) from exc
        except EgressError as exc:
            logger.warning("3D tiles %s fetch refused for project %s: %s", what, project_id, exc)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"the 3D tiles {what} could not be fetched",
            ) from exc
        except httpx.HTTPError as exc:
            # A host that is merely down is an upstream failure, not a Lodge
            # fault. Letting it escape as a 500 also hands a traceback to any
            # error reporter that captures frame locals, and this frame holds
            # the upstream URL.
            logger.warning(
                "3D tiles %s fetch failed for project %s: %s",
                what,
                project_id,
                type(exc).__name__,
            )
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"the 3D tiles {what} could not be fetched",
            ) from exc
    declared = content_type.split(";", 1)[0].strip().lower()
    if declared not in allowed_content_types:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=(f"the 3D tiles source returned {declared or 'no content type'} for a {what}"),
        )
    return body


def _is_terminal_upstream_status(upstream_status: int) -> bool:
    """Whether asking the source again could give a different answer.

    Only 4xx, and not 408 or 429 -- those are "not now", which is exactly the
    case where remembering the refusal turns a momentary slowdown into a hole
    in the model that lasts ten minutes.
    """

    return 400 <= upstream_status < 500 and upstream_status not in (408, 429)


def _missing_response(what: str) -> HTTPException:
    """The answer for an object the source does not have.

    404 rather than 502, because that is what it is, and the cache header stops
    the browser asking again for as long as the server remembers the miss.
    """

    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=f"the 3D tiles source has no {what} at that path",
        headers={"Cache-Control": f"private, max-age={int(TILES3D_MISSING_TTL_SECONDS)}"},
    )


def _is_known_missing(memory_key: str) -> bool:
    entry = _missing_objects.get(memory_key)
    if entry is None:
        return False
    if entry <= time.monotonic():
        del _missing_objects[memory_key]
        return False
    return True


def _remember_missing(memory_key: str) -> None:
    _missing_objects.pop(memory_key, None)
    _missing_objects[memory_key] = time.monotonic() + TILES3D_MISSING_TTL_SECONDS
    while len(_missing_objects) > TILES3D_MISSING_ENTRIES:
        _missing_objects.popitem(last=False)


async def _consume_rate_limit_token(project_id: uuid.UUID) -> None:
    """Spend one object from the project's minute budget, or raise 429.

    Fixed window in Redis with the same fail-open posture as the basemap's:
    a Redis outage must not turn every camera move into an error page, and the
    process-wide semaphore still bounds in-flight upstream work meanwhile.
    """

    try:
        from backend.core.clients.redis import get_redis

        client = get_redis()
    except Exception as exc:  # noqa: BLE001
        logger.warning("3D tiles rate limiter Redis unavailable: %s; admitting", exc)
        return

    now = time.time()
    minute = int(now // 60)
    bucket = f"{_RATE_LIMIT_NAMESPACE}:{project_id}:{minute}"
    try:
        pipe = client.pipeline(transaction=False)
        pipe.incr(bucket)
        pipe.expire(bucket, _RATE_LIMIT_BUCKET_TTL_SECONDS)
        count = int((await asyncio.to_thread(pipe.execute))[0])
    except Exception as exc:  # noqa: BLE001
        logger.warning("3D tiles rate limiter Redis pipe failed: %s; admitting", exc)
        return

    if count > TILES3D_OBJECTS_PER_MINUTE:
        retry_after = max(1, int(60 - (now - minute * 60)) + 1)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="3D tiles budget exhausted for this project; slow down",
            headers={
                "Retry-After": str(retry_after),
                "X-RateLimit-Limit": str(TILES3D_OBJECTS_PER_MINUTE),
                "X-RateLimit-Remaining": "0",
            },
        )


# ---------------------------------------------------------------------------
# Two-tier cache
# ---------------------------------------------------------------------------


def _binary_response(
    *, payload: bytes, etag: str, media_type: str, if_none_match: Optional[str]
) -> Response:
    headers = {
        # A tileset and its content are immutable for a (source, path): the
        # source token pins the resolved root URL, so a configuration change
        # mints new URLs rather than new bytes at old ones.
        "Cache-Control": "private, max-age=604800",
        "ETag": f'"{etag}"',
        # The bytes come from a third party and are served from this API's own
        # origin, so the declared type must be the only type considered.
        "X-Content-Type-Options": "nosniff",
    }
    if _if_none_match_hit(if_none_match, etag):
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    return Response(content=payload, media_type=media_type, headers=headers)


def _if_none_match_hit(header: Optional[str], etag: str) -> bool:
    """Whether ``If-None-Match`` already names these bytes.

    Handles the comma list and the weak prefix a proxy may add. ``*`` matches
    anything per RFC 9110.
    """

    if not header:
        return False
    for candidate in header.split(","):
        token = candidate.strip()
        if token == "*":
            return True
        if token.startswith("W/"):
            token = token[2:]
        if token.strip('"') == etag:
            return True
    return False


def _memory_key(tenant_token: str, project_id: uuid.UUID, identity: str) -> str:
    """The in-process key. Carries the DURABLE key as well as the identity, so
    a direct-mapped slot collision cannot resolve to the wrong object here
    either: two objects sharing a slot are two distinct memory entries."""

    cache_key = _cache_key(tenant_token=tenant_token, project_id=project_id, identity=identity)
    return f"{cache_key}|{identity}"


def _cache_key(*, tenant_token: str, project_id: uuid.UUID, identity: str) -> str:
    slot = int.from_bytes(hashlib.sha256(identity.encode("utf-8")).digest()[:4], "big")
    slot %= TILES3D_CACHE_SLOTS
    return f"network-tiles3d/{tenant_token}/{project_id}/slot-{slot:05d}.bin"


async def _cached_object(
    *, tenant_token: str, project_id: uuid.UUID, identity: str
) -> Optional[tuple[bytes, str]]:
    """The object's bytes and ETag from either tier, or None."""

    memory_key = _memory_key(tenant_token, project_id, identity)
    entry = _memory_cache.get(memory_key)
    if entry is not None:
        _memory_cache.move_to_end(memory_key)
        return entry
    storage = _cache_backend()
    if storage is None:
        return None
    cache_key = _cache_key(tenant_token=tenant_token, project_id=project_id, identity=identity)
    cached = await asyncio.to_thread(_read_cache_blob, storage, cache_key, identity)
    if cached is not None:
        _remember_object(memory_key, cached)
    return cached


def _remember_object(memory_key: str, entry: tuple[bytes, str]) -> None:
    """Hold an object in the process, evicting least-recently-served entries.

    An object larger than the whole budget is not held at all, rather than
    emptying the cache to make room for one tile nobody asked for twice.
    """

    global _memory_cache_bytes

    payload = entry[0]
    if len(payload) > TILES3D_MEMORY_CACHE_BYTES:
        return
    previous = _memory_cache.pop(memory_key, None)
    if previous is not None:
        _memory_cache_bytes -= len(previous[0])
    _memory_cache[memory_key] = entry
    _memory_cache_bytes += len(payload)
    while _memory_cache_bytes > TILES3D_MEMORY_CACHE_BYTES:
        _, evicted = _memory_cache.popitem(last=False)
        _memory_cache_bytes -= len(evicted[0])


def _encode_cache_blob(identity: str, etag: str, payload: bytes) -> bytes:
    """Frame the object with the identity that owns the slot and its ETag.

    A direct-mapped slot can hold a different object than the one being asked
    for; storing the identity inside the blob turns that from a wrong answer
    into a cache miss. The ETag rides in the frame because it is a property of
    these bytes and never changes, and re-digesting up to 16 MB on every cache
    hit is the same answer paid for again.
    """

    encoded = identity.encode("utf-8")
    return (
        _CACHE_MAGIC
        + struct.pack(">H", len(encoded))
        + encoded
        + etag.encode("ascii").ljust(_CACHE_ETAG_BYTES, b"0")[:_CACHE_ETAG_BYTES]
        + payload
    )


def _read_cache_blob(
    storage: ObjectStorageBackend, key: str, identity: str
) -> Optional[tuple[bytes, str]]:
    """The cached object and its ETag, or None on any kind of miss."""

    try:
        blob = storage.get(key)
    except ObjectNotFoundError:
        return None
    except Exception:
        # A cache read failure is never a request failure. Log and refetch.
        logger.warning("3D tiles cache read failed for %s", key, exc_info=True)
        return None
    header = len(_CACHE_MAGIC) + 2
    if len(blob) < header or not blob.startswith(_CACHE_MAGIC):
        return None
    (identity_length,) = struct.unpack(">H", blob[len(_CACHE_MAGIC) : header])
    stored_identity = blob[header : header + identity_length].decode("utf-8", "replace")
    if stored_identity != identity:
        return None
    etag_start = header + identity_length
    payload_start = etag_start + _CACHE_ETAG_BYTES
    if len(blob) < payload_start:
        return None
    etag = blob[etag_start:payload_start].decode("ascii", "replace")
    return blob[payload_start:], etag


def _schedule_durable_write(cache_key: str, identity: str, etag: str, payload: bytes) -> None:
    """Write a freshly fetched object to the disk tier off the request path.

    The object is already in the in-process cache, so the disk copy buys a warm
    start for the NEXT process rather than this response. Writes in flight are
    bounded and the excess dropped rather than queued: a dropped write costs one
    refetch after a restart, while a backlog of 16 MB payloads is a memory
    failure during exactly the burst that produced it.
    """

    storage = _cache_backend()
    if storage is None:
        return
    if len(_pending_durable_writes) >= TILES3D_MAX_PENDING_CACHE_WRITES:
        logger.debug(
            "3D tiles cache write dropped; %d already in flight", len(_pending_durable_writes)
        )
        return

    def frame_and_put() -> None:
        # Framed in the worker thread: the copy is the size of the object, and
        # the event loop is what a burst is starving.
        storage.put(
            cache_key,
            _encode_cache_blob(identity, etag, payload),
            content_type="application/octet-stream",
        )

    async def write() -> None:
        try:
            await asyncio.to_thread(frame_and_put)
        except Exception:  # noqa: BLE001
            logger.warning("3D tiles cache write failed for %s", cache_key, exc_info=True)

    task = asyncio.get_running_loop().create_task(write())
    # Held so the loop does not garbage-collect a task nobody awaits.
    _pending_durable_writes.add(task)
    task.add_done_callback(_pending_durable_writes.discard)


@lru_cache(maxsize=8)
def _disk_cache(root: str) -> LocalFilesystemBackend:
    """The on-disk tier for ``root``.

    Constructed directly rather than through ``get_object_storage`` for the
    reasons ``basemap._disk_tile_cache`` sets out wrapper by wrapper: these are
    third-party geometry bytes, a fixed-slot scratch tree is not part of a
    tenant's durable footprint, and the key already carries the tenant. Mode
    0700 because a path here names the project and the ground an analyst was
    looking at.
    """

    try:
        pathlib.Path(root).mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(root, 0o700)
    except OSError:
        logger.warning("3D tiles cache root %s could not be prepared", root, exc_info=True)
    return LocalFilesystemBackend(root)


def _cache_root() -> str:
    """Where the disk tier keeps its slots.

    Beside ``storage_root``, never inside it: this is scratch an operator is
    meant to be able to delete outright, and nesting it under the
    object-storage root puts a throwaway tree one ``rm -rf`` away from durable
    blobs.
    """

    configured = (settings.tiles3d_cache_root or "").strip()
    if configured:
        return configured
    storage_root = pathlib.Path(settings.storage_root or "./data")
    return str(storage_root.parent / "tiles3d-cache")


def _cache_backend() -> Optional[ObjectStorageBackend]:
    """The tier that holds cached objects, or None when there is no lower tier.

    Reads ``basemap_tile_cache_tier`` deliberately: the tier question is
    whether this replica has a writable local disk, which is a fact about the
    deployment rather than about which route is asking. Per replica is correct
    here for the same reason it is for tiles -- the identity pins the resolved
    root URL, so two replicas cannot disagree about an object's bytes, and a
    miss costs one upstream fetch on one replica once.
    """

    tier = settings.basemap_tile_cache_tier
    if tier == "none":
        return None
    if tier == "object_storage":
        return get_object_storage()
    return _disk_cache(_cache_root())


def reset_tiles3d_caches() -> None:
    """Drop every in-process tier. For tests that change configuration.

    Exported rather than reached into: a test that mutates ``settings`` and
    then reads a stale allowlist or a stale rewritten tileset is testing the
    previous configuration, which is the kind of green that hides a real
    regression.
    """

    global _memory_cache_bytes

    _allowlist_cache.clear()
    _memory_cache.clear()
    _memory_cache_bytes = 0
    _missing_objects.clear()


__all__ = [
    "MAX_TILES3D_CONTENT_BYTES",
    "MAX_TILES3D_TILESET_BYTES",
    "MAX_TILES3D_TILESET_DEPTH",
    "MAX_TILES3D_TILESET_NODES",
    "TILES3D_CACHE_SLOTS",
    "TILES3D_MAX_CONCURRENT_FETCHES",
    "TILES3D_MEMORY_CACHE_BYTES",
    "TILES3D_OBJECTS_PER_MINUTE",
    "TILES3D_USER_AGENT",
    "reset_tiles3d_caches",
    "router",
]
