"""Server-side basemap tile proxy for the geographic pane.

An analyst's browser must never fetch tiles from a third-party host directly.
The tile requests trace the viewport, and the viewport of a defense-industrial-
base analysis is the question being asked; leaking it, plus the workstation
address, to a public CDN is a disclosure the pane exists to avoid. Proxying
also makes an air-gapped tile set a configuration change rather than a code
change.

Everything a proxy of this shape can be abused for is bounded here, in this
order, cheapest first:

1. ``z``/``x``/``y`` are range-checked before anything else. A z=20 pyramid is
   roughly a trillion tiles; unchecked coordinates are an unbounded fetch
   surface reachable by anyone holding ``ontology.data.read``.
2. The project is resolved from the path, which is why the path carries a
   project segment at all: without it neither the capability proof nor the
   per-project rate limit and cache can be resolved.
3. The configured template is validated as an https URL with a fixed host.
   Deployment-configured map hosts are authorized automatically for this proxy
   only; explicit project hosts remain additive and agent egress is unchanged.
   There is deliberately NO private-address regex table here. A regex over the
   hostname cannot see what the name resolves to, so it never catches the case
   that matters -- a public name with a private A record -- while reading as
   though it does.
4. The fetch goes through ``fetch_public_url``, never a hand-rolled client.
   That is the guard that rejects private, loopback and link-local peers, that
   re-authorises every redirect hop, and that checks the CONNECTED PEER rather
   than the address it resolved a moment earlier, which is the only thing that
   stops DNS rebinding. Validate-then-fetch-yourself is the TOCTOU that guard's
   own docstring warns about.
5. Fetches are rate limited per project against the shared Redis counter and
   globally concurrency-capped, so a viewer panning at full speed cannot pin
   the API's thread pool.
6. The cache is two tiers, and NEITHER of them is the general object store.
   The lower tier is a fixed-size direct-mapped set of slots per project on
   LOCAL DISK: not a TTL and not a reaper, because a bounded slot count is a
   hard ceiling that needs no index and no sweep, and a slot collision costs
   one refetch. In front of it sits a bounded in-process byte cache. A tile is
   immutable for a (template, z, x, y), which is what makes holding its bytes
   safe in both tiers. A terminal status from the source is remembered the same
   way and for the same reason: a source with sparse coverage answers 404 for
   everything outside it, and refetching those on every pan spends the budget
   and the fetch slots that the tiles an analyst can actually see are waiting
   for.

   The tier choice is the whole performance story of this route. Tiles were
   originally cached through ``get_object_storage()``, and on a deployment
   where that is Azure Blob every cold tile paid a ~209 ms blob get before the
   ~236 ms upstream fetch and a ~232 ms blob put after it. One zoom gesture
   asks for ~98 tiles, so ~196 wide-area round trips, and the pane took 24-27
   seconds to redraw: the cache was several times slower than the tile host it
   existed to avoid. See ``_tile_cache_backend`` for why per-replica local disk
   is not a compromise here but the correct tier, and why a deployment does not
   have to know any of this to get a fast map.

Nothing blocking runs on the event loop. One zoom-out issues thirty to sixty
tile requests, and every one of them touches Postgres for authorisation, the
project's additive egress policy and object storage. Each of those hops is
moved into a worker thread, and the project policy is answered from a
short-lived cache instead of a second session per tile.

Authorisation is the one thing that is never cached and never hoisted. The
capability proof and the export-control proof run against the database on
every single tile, cache hit or not: access can be revoked mid-session, and
a proxy that serves a cached tile to a caller it did not just authorise is a
proxy that serves it to a removed member.

Two PAYLOAD CLASSES travel this route, on two extensions, and they are kept
apart deliberately rather than by convention. ``.png`` carries an image --
either a picture of the ground or an elevation raster, both of which are PNGs
and neither of which this module decodes -- and ``.pbf`` carries a Mapbox
Vector Tile. They share every guard above because the tile PYRAMID is identical:
same ``{z}/{x}/{y}``, same coordinate range check, same host policy, same
``fetch_public_url``, same rate limit, same two cache tiers. What differs is
one frozenset of acceptable upstream content types and one media type on the
way out, so the alternative to sharing was a second copy of the whole proxy.

The class is part of a tile's CACHE IDENTITY, not merely of its route. A
deployment can point one style at a raster template and another at a vector
one, and both resolve to a ``(source token, z, x, y)``; without the class in
the identity, a vector request could be answered from a slot a raster request
filled and served as ``application/x-protobuf``. The cache magic moved to
LODGEBM3 in the same change, so no frame written before the class existed is
even parsed.

A STYLE IS EITHER A TEMPLATE OR A DOCUMENT
------------------------------------------
Everything above describes a style configured as a tile TEMPLATE: the pane
composes ``{z}/{x}/{y}`` itself and the two routes above serve the pyramid.
That is still the default, and it is how the terrain pyramid is served.

A style may instead be configured as a MapLibre STYLE DOCUMENT, which is not a
tile source but a document that NAMES tile sources, font ranges and an icon
sheet. MapLibre needs every one of them, and a browser handed the document
unchanged would fetch every one of them straight from the tile host -- one
proxied request turned into a dozen direct ones, which is the disclosure this
module exists to prevent. So five further routes serve a document-configured
style: ``/style/`` and ``/tilejson/`` fetch the two kinds of JSON document and
REWRITE every URL inside them onto this proxy, and ``/tiles/``, ``/glyphs/``
and ``/sprite/`` serve the bytes those documents then point at. All five reuse
the guards above unchanged -- authorisation per request, the project's egress
allowlist, ``fetch_public_url``, the size caps, the rate limit and both cache
tiers.

The rewriting is the security core of those routes and lives in
``config_basemap_style``; the discipline is the one ``config_tiles3d`` states
for 3D tilesets, because the failure is identical -- a server that fetches
whatever URL a remote document names is an open proxy wearing an allowlist. The
part worth knowing at this level is that a refused URL is REMOVED rather than
forwarded, and that removing a source also removes the layers that referenced
it: MapLibre treats a layer naming an absent source as a style validation error
and renders nothing at all, so that pairing is the difference between a map
missing one overlay and a blank canvas.

A style configured BOTH ways is refused rather than resolved by precedence. The
two carry different tile URLs under one style name and one ``/config``
response, so whichever lost would still be reachable through half the routes.
An operator moving an existing style from a template to a document therefore has
to UNSET the template variable, and the refusal names both of them.

One deployment constraint travels with these routes, stated in full on
``config_basemap_style``: a document-configured style is pinned to its HOST
rather than to a directory, because every published style keeps its fonts,
sprites and tiles in sibling directories above itself. That lets this proxy read
anything on that host matching an allowed suffix -- nothing on a public tile
CDN, where every byte is already public, and not nothing anywhere else. A style
must never be pointed at a host that also serves private content.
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
from typing import Literal, NamedTuple, Optional, cast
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
from backend.config.basemap import BASEMAP_TERRAIN_STYLE
from backend.config.basemap_style import (
    BASEMAP_STYLE_GLYPH_SUFFIX,
    BASEMAP_STYLE_SPRITE_SUFFIXES,
    BASEMAP_STYLE_TILE_SUFFIXES,
    BASEMAP_STYLE_URL_ENV_PREFIX,
    BasemapStyleConfigError,
    BasemapStyleUriError,
    basemap_style_relative_path,
    basemap_style_upstream_url,
    is_basemap_style_document_path,
    rewrite_basemap_style,
    rewrite_basemap_tilejson,
    validate_basemap_style_url,
)
from backend.config.platform import (
    BASEMAP_ENCODING_ENV_PREFIX,
    BASEMAP_TEMPLATE_ENV_PREFIX,
    MAX_BASEMAP_ZOOM,
    basemap_style_env_suffix,
    validate_basemap_tile_template,
)
from backend.core.auth.base import AuthUser
from backend.core.sandbox.basemap_egress import effective_basemap_allowlist
from backend.models.projects.projects import Project
from backend.modules.object_storage.base import ObjectNotFoundError, ObjectStorageBackend
from backend.modules.object_storage.factory import get_object_storage
from backend.modules.object_storage.local import LocalFilesystemBackend

logger = logging.getLogger(__name__)

router = APIRouter()

# Upper bound on one tile. A 256px or 512px raster tile is tens of kilobytes;
# a megabyte is already an anomaly and two is a refusal. The same ceiling
# covers vector tiles: a dense MVT over a European city centre at zoom 14 is a
# few hundred kilobytes, so two megabytes is as far outside the distribution
# for one payload class as for the other.
MAX_BASEMAP_TILE_BYTES = 2 * 1024 * 1024
BASEMAP_FETCH_TIMEOUT_SECONDS = 8.0

# Cached tiles per project. Direct-mapped: the tile's identity hashes to a
# slot and a new tile overwrites whatever occupied it. That is a hard storage
# ceiling (slots x tile size, worst case roughly 120 MB per project, in
# practice a tenth of that at real tile sizes) with no index, no TTL
# bookkeeping and no sweep job, at the cost of a refetch on collision. The
# ceiling is what makes it safe to put this cache on the replica's own disk:
# it cannot grow into the volume the rest of the process needs.
BASEMAP_CACHE_SLOTS = 4096

# Bytes of decoded tile held in the process, in front of the on-disk cache.
# 48 MB is roughly 1,500 raster tiles, which covers the working set of several
# panes at once; past that the least recently served tile is dropped and costs
# one local read. Sized in BYTES rather than entries because the tile cap is
# 2 MB and an entry count would let a handful of outsized tiles decide the
# footprint.
BASEMAP_MEMORY_CACHE_BYTES = 48 * 1024 * 1024

# Lower-tier writes allowed to be in flight at once. Each holds its tile's
# bytes until it completes, so this is also the memory the write path may hold
# on top of the cache above.
BASEMAP_MAX_PENDING_CACHE_WRITES = 32

# Per-project fetch budget, counted in a shared Redis minute bucket so the
# number means the same thing with one API worker or with twenty. 600/minute is
# the 10/s sustained rate the pane was designed around: faster than a human can
# pan, far below what it takes to make the upstream host notice us, and loose
# enough within the minute to absorb the tile storm of a single zoom-out.
BASEMAP_TILES_PER_MINUTE = 600
# 70s, matching ``modules/api_keys/rate_limit``: the bucket lives for its
# minute plus a 10s grace so a write near the roll-over cannot race the expiry.
_RATE_LIMIT_BUCKET_TTL_SECONDS = 70
_RATE_LIMIT_NAMESPACE = "lodge:ratelimit:basemap_tiles"
# Ceiling on simultaneous upstream fetches across the whole process, so a pan
# storm cannot occupy every worker thread. Deliberately a small number, and
# raised only from 8 to 12: a six-step wheel zoom asks for roughly a hundred
# tiles, and the constraint on how fast to drain that is the tile host, not
# this process. A browser opens about six connections per host on its own, so
# twelve process-wide is two browsers' worth of parallelism against a source
# whose usage policy forbids heavy use. Anything higher starts to look like a
# bulk download, and a source that blocks this deployment's address is what an
# analyst experiences as the map breaking. The per-project budget of
# BASEMAP_TILES_PER_MINUTE still caps the sustained rate, and both cache tiers
# sit in front of this, so only genuine misses ever reach the host.
BASEMAP_MAX_CONCURRENT_FETCHES = 12

# Sent on every upstream tile fetch. OpenStreetMap's tile usage policy requires
# a User-Agent that identifies the application, and an unidentified client
# issuing tile requests in parallel is the first one a donated tile server
# blocks. Overridable because the policy asks for a contact that can be reached
# about THIS deployment, which only the deployment knows.
_DEFAULT_BASEMAP_USER_AGENT = "Lodge/1.0 basemap proxy (+https://joinlodge.com)"
BASEMAP_USER_AGENT = (
    os.environ.get("LODGE_BASEMAP_USER_AGENT", "").strip() or _DEFAULT_BASEMAP_USER_AGENT
)

# How long a terminal upstream status is remembered for a tile. A source with
# sparse coverage answers 404 for every tile outside it, and without this the
# pane refetches all of them on every pan, spending rate-limit budget and fetch
# slots that the tiles an analyst can actually see are queued behind. Ten
# minutes is short enough that a source gaining coverage shows up while the
# operator is still looking at the pane.
BASEMAP_MISSING_TILE_TTL_SECONDS = 600.0
# Bound on remembered misses, evicted least-recently-recorded. A miss costs one
# refetch, so the cache may be small; this is only a memory ceiling.
BASEMAP_MISSING_TILE_ENTRIES = 8192

_STYLE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
# The one style the unsuffixed ``LODGE_BASEMAP_TILE_TEMPLATE`` answers for. A
# deployment with a single tile set configures that variable and its panes ask
# for this style by name; every other style needs its own suffixed variable.
DEFAULT_BASEMAP_STYLE = "default"
# The shape of ``_source_token``: sixteen hex characters, checked before the
# path segment is used for anything.
_SOURCE_TOKEN_RE = re.compile(r"^[0-9a-f]{16}$")

# How a style's elevation bytes are packed, as declared by the operator. The
# set is closed in ``config_basemap``; this is the type the route hands out.
BasemapTileEncoding = Literal["rgb", "terrarium"]

# The style whose tiles are elevation rather than a picture of the ground.
# Its name lives in ``config_basemap`` and is re-exported here: the placement
# pass samples ground elevation from this same configured source, and a domain
# module must not import an API module to learn which style that is. One
# spelling of it, in the place both layers already depend on.


class _TilePayload(NamedTuple):
    """One class of tile the proxy serves, and how it is recognised.

    ``name`` rides in the cache identity, which is what stops a request for one
    class being answered from a slot the other filled. ``upstream`` is what the
    source must DECLARE for the bytes to be served at all -- an explicit set,
    never a prefix test, because the response is returned from this API's own
    origin and ``image/svg+xml`` is an image by a prefix test and a scriptable
    document by every other measure.
    """

    name: str
    media_type: str
    upstream: frozenset[str]


_RASTER_TILE = _TilePayload(
    name="raster",
    media_type="image/png",
    upstream=frozenset({"image/png", "image/jpeg", "image/jpg", "image/webp"}),
)

# Mapbox Vector Tiles. Two content types because the format has two spellings in
# the wild and both are the same protobuf: ``application/x-protobuf`` is what
# most tile servers send, ``application/vnd.mapbox-vector-tile`` is the
# registered one. Deliberately NOT ``application/octet-stream``: a source that
# cannot say what it is sending is a source this proxy will not relay from its
# own origin.
_VECTOR_TILE = _TilePayload(
    name="vector",
    media_type="application/vnd.mapbox-vector-tile",
    upstream=frozenset({"application/x-protobuf", "application/vnd.mapbox-vector-tile"}),
)

# The remaining payload classes a MapLibre style needs. Each is an EXPLICIT
# set of upstream content types and one media type out, for the reason
# ``_TilePayload`` states: these bytes come from a third party and are served
# from this API's own origin, so a prefix test is not a check.
_JPEG_TILE = _TilePayload(
    name="jpeg",
    media_type="image/jpeg",
    upstream=frozenset({"image/jpeg", "image/jpg"}),
)
_WEBP_TILE = _TilePayload(
    name="webp",
    media_type="image/webp",
    upstream=frozenset({"image/webp"}),
)
# A glyph range is a protobuf, but NOT a Mapbox Vector Tile, and it is served
# under its own media type rather than the vector tile's: a font range labelled
# as tile geometry is this proxy asserting something about bytes it did not
# check. ``application/octet-stream`` is accepted because the common font
# servers send it and a glyph range has no registered type of its own.
_GLYPH_RANGE = _TilePayload(
    name="glyph",
    media_type="application/x-protobuf",
    upstream=frozenset({"application/x-protobuf", "application/octet-stream"}),
)
# The sprite index: a JSON map from icon name to a rectangle in the sheet. It
# names no URL, which is why it is relayed rather than walked.
_SPRITE_INDEX = _TilePayload(
    name="sprite-index",
    media_type="application/json",
    upstream=frozenset({"application/json"}),
)
_STYLE_DOCUMENT = _TilePayload(
    name="style",
    media_type="application/json",
    upstream=frozenset({"application/json"}),
)

# Which payload class a suffix names, per route. Per route rather than one
# shared table because the same suffix means different bytes in different
# places: ``.pbf`` under ``/tiles/`` is vector geometry and under ``/glyphs/``
# is a font range, and serving either under the other's media type is a
# mislabelling this proxy would be the author of.
_TILE_PAYLOADS: dict[str, _TilePayload] = {
    ".pbf": _VECTOR_TILE,
    ".mvt": _VECTOR_TILE,
    ".png": _RASTER_TILE,
    ".jpg": _JPEG_TILE,
    ".jpeg": _JPEG_TILE,
    ".webp": _WEBP_TILE,
}
_SPRITE_PAYLOADS: dict[str, _TilePayload] = {
    ".json": _SPRITE_INDEX,
    ".png": _RASTER_TILE,
}

# Upper bound on one style or TileJSON document. A style with every OpenMapTiles
# layer in it is a few hundred kilobytes; two megabytes is already outside the
# distribution, and the walk below holds the parsed form in memory to rewrite it.
MAX_BASEMAP_STYLE_BYTES = 2 * 1024 * 1024
# Upper bound on one sprite sheet. Larger than a tile because an @2x sheet for a
# full icon set is a single PNG of every icon at once, where a tile is one
# square of one pyramid.
MAX_BASEMAP_SPRITE_BYTES = 8 * 1024 * 1024
# Bound on the remainder a client may ask for under a style. The remainder is
# part of a cache identity, and an identity a caller can grow without limit is a
# way to fill the process cache from one path.
MAX_BASEMAP_ASSET_PATH_CHARS = 1024

# Bumped from LODGEBM2 when the payload class entered the cache identity. An
# older blob fails the magic check, which is already a cache miss, so no reader
# can mistake a frame written before the class existed for one that carries it.
_CACHE_MAGIC = b"LODGEBM3"
# Hex sha256, fixed width, so the frame needs no length prefix for it.
_CACHE_ETAG_BYTES = 64

# Least-recently-served first. Touched only from the event loop, between
# awaits, so it needs no lock: every mutation below is a straight-line block of
# synchronous statements.
_memory_cache: "OrderedDict[str, tuple[bytes, str]]" = OrderedDict()
_memory_cache_bytes = 0
# Tiles the source answered a terminal status for, and when that expires.
# Same single-threaded event-loop discipline as _memory_cache above.
_missing_tiles: "OrderedDict[str, float]" = OrderedDict()
_pending_durable_writes: "set[asyncio.Task[None]]" = set()
_fetch_semaphore = asyncio.Semaphore(BASEMAP_MAX_CONCURRENT_FETCHES)


class BasemapConfigError(ValueError):
    """The project has no usable basemap configuration."""


class BasemapConfig(BaseModel):
    """What the pane needs before it can ask for a tile.

    ``source`` is the token that names the resolved tile-URL template, and it
    is None exactly when ``reason`` says why no tile can be served.

    The last three fields are what a tile's BYTES cannot tell a client. An
    elevation PNG does not say which of the two packings its channels hold, a
    tile does not say what its edge length is, and no tile says which is the
    last level its source has. Each is deployment configuration, answered here
    once per pane rather than guessed per tile, because every guess has a
    failure mode that renders successfully and is wrong: the wrong elevation
    decoder yields a plausible landscape, the wrong tile size yields a map at
    the wrong scale, and a level the source does not have yields a hole that
    costs a fetch slot and a rate-limit token to discover.
    """

    style: str
    source: Optional[str]
    reason: Optional[Literal["not_configured", "not_permitted"]]
    detail: Optional[str]
    # ``rgb`` or ``terrarium`` for an elevation style, None for every style
    # whose tiles are a picture rather than a measurement.
    encoding: Optional[Literal["rgb", "terrarium"]]
    max_zoom: int
    tile_size: int
    # The remainder that addresses this style's MapLibre style document through
    # the proxy, or None for a style that is a plain tile pyramid. It is what
    # tells the pane which of the two kinds of style it is holding: with it, the
    # pane loads a document that names its own sources; without it, the pane
    # composes tile URLs from the token and the coordinates itself.
    style_document: Optional[str]


def _source_token(template: str) -> str:
    """Short stable name for a resolved tile-URL template.

    Sixteen hex characters, enough that two configured sources cannot collide
    and short enough to sit in a tile path. This one function is the identity
    used by the tile URL, by the durable cache slot and by the in-process
    cache, which is what keeps the browser's cache and the server's from
    disagreeing about which source a byte came from.

    KEYED, not a bare digest. Every viewer is handed this token, and a tile
    template commonly carries a subscription key in its query string, so an
    unkeyed sha256 would be an offline grind against a candidate template --
    guess the account, confirm it against a value the deployment published.
    HMAC under the deployment secret has the same stability and collision
    properties and no such handle. It is stable across replicas and restarts
    because the secret is; rotating the secret mints new tokens, which reads
    to a pane exactly like a change of tile source and costs one reload.
    """

    return hmac.new(
        settings.secret_key.encode("utf-8"),
        template.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()[:16]


class BasemapStyleCatalog(BaseModel):
    """The ground styles this deployment can draw, by name only."""

    styles: list[str]


def _basemap_style_id(suffix: str) -> str:
    """The style id a deployment suffix answers for: the inverse of
    ``basemap_style_env_suffix``, which uppercases and turns ``-`` into ``_``."""

    return suffix.lower().replace("_", "-")


@router.get("/basemap/{project_id}/styles", response_model=BasemapStyleCatalog)
async def list_basemap_styles(
    response: Response,
    project_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> BasemapStyleCatalog:
    """Name every ground style this deployment configures as cartography.

    Names only, never URLs or hosts: the same disclosure ``/config`` makes for
    one style, for all of them at once, so a pane can offer the operator a
    choice of cartography without the bundle knowing what was deployed. Only
    style documents are named; a plain tile template has no cartography to
    choose, and the elevation style is a measurement drawn under whichever
    ground style is chosen.
    """

    def authorize() -> None:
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
    response.headers["Cache-Control"] = "no-store"

    names = {
        _basemap_style_id(suffix)
        for suffix, url in settings.basemap_style_urls.items()
        if suffix and url.strip()
    }
    return BasemapStyleCatalog(
        styles=sorted(
            name for name in names if name != BASEMAP_TERRAIN_STYLE and _STYLE_RE.match(name)
        )
    )


@router.get("/basemap/{project_id}/{style}/config", response_model=BasemapConfig)
async def get_basemap_config(
    response: Response,
    project_id: uuid.UUID,
    style: str = Path(..., max_length=32),
    user: AuthUser = Depends(get_current_user),
) -> BasemapConfig:
    """Name the tile source this project's pane should draw from.

    The pane cannot construct a tile URL without this: the URL carries a token
    for the RESOLVED template, which is the only thing that makes an operator's
    change of tile source reach a browser holding a week of cached tiles.

    An unusable configuration is reported as a reason rather than as an error
    status. Both reasons are ordinary deployment states -- nothing configured,
    or a host outside the effective map policy -- and the pane's answer to each
    is the same graticule plus a sentence, which it can now show before issuing
    a single tile request instead of after a screenful of them are refused.
    """

    if not _STYLE_RE.match(style):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="unknown basemap style",
        )

    def authorize() -> None:
        """Prove the caller may read this project.

        The same two proofs the tile route makes, inline for the same reason:
        they belong at the route boundary and are read from this function's own
        source by the API surface contract.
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

    # Never cached. This is the response that TELLS a client its tiles are
    # stale, so a cached copy of it would put the client one configuration
    # change behind for as long as the entry lived.
    response.headers["Cache-Control"] = "no-store"

    # The declared shape of the source is reported whether or not a token can
    # be handed out: these come from their own variables, so "this style is
    # declared 512px and stops at 15" stays true of a deployment whose template
    # is missing or whose host is not yet allowlisted, and an operator fixing
    # one is not told the others are unset as well.
    max_zoom = _style_max_zoom(style)
    tile_size = _style_tile_size(style)

    # The style document first, because a style configured that way has no tile
    # template of its own: the document names its sources, and the template
    # resolution below would report the absent variable as the reason nothing
    # can be served, which is the wrong thing to tell an operator who
    # configured the style correctly.
    try:
        style_url = _basemap_style_document(style)
    except BasemapConfigError as exc:
        return BasemapConfig(
            style=style,
            source=None,
            reason="not_configured",
            detail=str(exc),
            encoding=None,
            max_zoom=max_zoom,
            tile_size=tile_size,
            style_document=None,
        )

    if style_url is not None:
        host = _validated_style_host(style_url)
        allowlist = await effective_basemap_allowlist(get_session, project_id)
        if host.lower().rstrip(".") not in allowlist:
            _log_host_not_allowlisted(project_id, host)
            return BasemapConfig(
                style=style,
                source=None,
                reason="not_permitted",
                detail=(
                    "the configured basemap host is not authorized by the deployment "
                    "or project egress policy; an operator must correct the deployment"
                ),
                encoding=None,
                max_zoom=max_zoom,
                tile_size=tile_size,
                style_document=None,
            )
        return BasemapConfig(
            style=style,
            source=_source_token(style_url),
            reason=None,
            detail=None,
            # No encoding: an elevation packing is a property of a tile
            # pyramid, and a document-configured style's pyramids are named by
            # its own sources rather than by this deployment's variables.
            encoding=None,
            max_zoom=max_zoom,
            tile_size=tile_size,
            style_document=basemap_style_relative_path(style_url),
        )

    try:
        template, encoding = _basemap_source(style)
        host = _validated_template_host(template)
    except BasemapConfigError as exc:
        return BasemapConfig(
            style=style,
            source=None,
            reason="not_configured",
            detail=str(exc),
            encoding=None,
            max_zoom=max_zoom,
            tile_size=tile_size,
            style_document=None,
        )

    allowlist = await effective_basemap_allowlist(get_session, project_id)
    if host.lower().rstrip(".") not in allowlist:
        # The reason code, not the host. Which third-party host this deployment
        # is configured against is deployment topology, and this response is
        # readable by anyone holding ``ontology.data.read``; the operator who
        # can act on it reads the log line below, which does name the host.
        _log_host_not_allowlisted(project_id, host)
        return BasemapConfig(
            style=style,
            source=None,
            reason="not_permitted",
            detail=(
                "the configured basemap host is not authorized by the deployment "
                "or project egress policy; an operator must correct the deployment"
            ),
            encoding=None,
            max_zoom=max_zoom,
            tile_size=tile_size,
            style_document=None,
        )
    return BasemapConfig(
        style=style,
        source=_source_token(template),
        reason=None,
        detail=None,
        encoding=encoding,
        max_zoom=max_zoom,
        tile_size=tile_size,
        style_document=None,
    )


@router.get("/basemap/{project_id}/{style}/{source}/{z}/{x}/{y}.png")
async def get_basemap_tile(
    project_id: uuid.UUID,
    style: str = Path(..., max_length=32),
    source: str = Path(..., max_length=16),
    z: int = Path(..., ge=0, le=MAX_BASEMAP_ZOOM),
    x: int = Path(..., ge=0),
    y: int = Path(..., ge=0),
    if_none_match: Optional[str] = Header(default=None, alias="If-None-Match"),
    user: AuthUser = Depends(get_current_user),
) -> Response:
    """Proxy one image basemap tile for a project's geographic pane.

    Image, not picture: this route carries both the ground imagery a style
    draws as scenery and the elevation rasters a terrain style draws as
    geometry. They are the same PNG pyramid over the wire and this module
    decodes neither, so they are one route; which of the two a style holds is
    stated by ``/config``'s ``encoding``, and only the client that decodes the
    bytes needs to know.

    ``source`` is the token ``/config`` handed out for the template resolved at
    that moment. It is in the path rather than in a header because a URL is the
    unit a browser cache is keyed on: with the token in it, a deployment that
    changes its tile source changes every tile URL, and a week-old tile from the
    previous source can no longer be answered for a request meant for the new
    one. Without it, the same URL addressed both, and a client filled the gaps
    in one source's cached tiles with the other's -- the patchwork of two
    generations on one screen that this segment exists to make impossible.

    Returns 410 when the token no longer names the configured source, so a pane
    that was open across the change reloads its configuration instead of being
    quietly served a second generation under the first one's URLs.

    Returns 409 when the deployment configures no basemap. That is the
    default, and it is deliberate: a project with nothing configured renders a
    graticule rather than silently calling out to a public tile host.

    Returns 304 when the caller already holds the tile. The browser is told to
    cache tiles for a week, but a reload revalidates every visible tile at
    once, and answering those with a header instead of two megabytes of raster
    is the difference between a pan that stutters and one that does not.
    """

    _validate_tile_path(style=style, source=source, z=z, x=x, y=y)

    def authorize() -> str:
        """Prove the caller may read this project, and name its storage scope.

        Defined here, not lifted to a module function: the capability and
        export-control proofs belong at the route boundary and are read from
        this function's own source by the API surface contract. Three DB round
        trips, which is why the whole block goes to a worker thread rather than
        running inline -- on the event loop they serialise a zoom-out's tile
        storm behind one another.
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

    return await _serve_basemap_tile(
        project_id=project_id,
        tenant_token=tenant_token,
        style=style,
        source=source,
        z=z,
        x=x,
        y=y,
        payload=_RASTER_TILE,
        if_none_match=if_none_match,
    )


@router.get("/basemap/{project_id}/{style}/{source}/{z}/{x}/{y}.pbf")
async def get_basemap_vector_tile(
    project_id: uuid.UUID,
    style: str = Path(..., max_length=32),
    source: str = Path(..., max_length=16),
    z: int = Path(..., ge=0, le=MAX_BASEMAP_ZOOM),
    x: int = Path(..., ge=0),
    y: int = Path(..., ge=0),
    if_none_match: Optional[str] = Header(default=None, alias="If-None-Match"),
    user: AuthUser = Depends(get_current_user),
) -> Response:
    """Proxy one Mapbox Vector Tile for a project's geographic pane.

    The same pyramid, the same guards and the same two cache tiers as the image
    route above; the extension is what names the payload class, and the class
    decides one content-type set on the way in and one media type on the way
    out. Everything else is shared, because a second copy of an audited proxy is
    a second copy of every refusal in it to keep in step.

    A vector tile rather than a picture of one because of what a PITCHED camera
    does to a raster: a raster basemap has its labels BAKED INTO THE IMAGE, so
    tilting the camera lays that text flat on the ground and smears it toward
    the horizon, and the further a name is from the viewer the less of it there
    is to read. Vector geometry arrives as coordinates and the client draws the
    labels in screen space, upright and at a legible size at every distance,
    which is the only version of a tilted map an analyst can actually read.

    Deliberately NOT a second style namespace: a deployment configures a style
    with a vector template exactly as it configures one with a raster template,
    and the pane asks for the extension that matches what it can draw. The
    payload class is nonetheless part of the CACHE identity, so a vector request
    can never be answered from a slot an image request filled.
    """

    _validate_tile_path(style=style, source=source, z=z, x=x, y=y)

    def authorize() -> str:
        """Prove the caller may read this project, and name its storage scope.

        Defined here rather than shared with the image route, for the reason
        that route's own copy states: the capability and export-control proofs belong
        at the route boundary and are read from this function's own source by
        the API surface contract. A helper both routes called would leave both
        entries in that inventory with no proof to point at.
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

    return await _serve_basemap_tile(
        project_id=project_id,
        tenant_token=tenant_token,
        style=style,
        source=source,
        z=z,
        x=x,
        y=y,
        payload=_VECTOR_TILE,
        if_none_match=if_none_match,
    )


@router.get("/basemap/{project_id}/{style}/{source}/style/{path:path}")
async def get_basemap_style_document(
    request: Request,
    project_id: uuid.UUID,
    style: str = Path(..., max_length=32),
    source: str = Path(..., max_length=16),
    path: str = Path(..., max_length=MAX_BASEMAP_ASSET_PATH_CHARS),
    if_none_match: Optional[str] = Header(default=None, alias="If-None-Match"),
    user: AuthUser = Depends(get_current_user),
) -> Response:
    """Proxy the MapLibre style document, with every URL in it rewritten.

    This is the security core of the style routes and is described in full in
    ``config_basemap_style``. What matters at this boundary: the document
    returned here contains no value the browser would FETCH that names a tile
    host -- sources, glyphs and sprite all address this proxy -- a source whose
    URL is refused is removed along with the layers that referenced it, and a
    TileJSON named by a source goes back through the sibling route so the
    second level is rewritten here too rather than parsed in the browser.

    Returns 410 when the token no longer names the configured style, so a pane
    open across a configuration change reloads instead of mixing two styles,
    and 409 when the deployment configures no style document, which is the
    default.
    """

    _validate_style_asset_path(style=style, source=source, path=path, kind="style")

    def authorize() -> str:
        """Prove the caller may read this project, and name its storage scope.

        Written out here rather than shared with the sibling routes: the capability
        and export-control proofs belong at the route boundary and are read
        from this function's own source by the API surface contract. They run
        on EVERY request, cache hit or not, because access can be
        revoked mid-session.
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

    return await _serve_style_document(
        request=request,
        project_id=project_id,
        tenant_token=tenant_token,
        style=style,
        source=source,
        remainder=path,
        kind="style",
        if_none_match=if_none_match,
    )


@router.get("/basemap/{project_id}/{style}/{source}/tilejson/{path:path}")
async def get_basemap_tilejson(
    request: Request,
    project_id: uuid.UUID,
    style: str = Path(..., max_length=32),
    source: str = Path(..., max_length=16),
    path: str = Path(..., max_length=MAX_BASEMAP_ASSET_PATH_CHARS),
    if_none_match: Optional[str] = Header(default=None, alias="If-None-Match"),
    user: AuthUser = Depends(get_current_user),
) -> Response:
    """Proxy one TileJSON document, with its tile templates rewritten.

    A style source names its pyramid indirectly through one of these, and a
    TileJSON relayed unchanged is the second level of the escape the style
    rewriting closes: the browser would read the upstream templates out of it
    and fetch every tile straight from the host, and rewriting the style would
    have bought nothing.
    """

    _validate_style_asset_path(style=style, source=source, path=path, kind="tilejson")

    def authorize() -> str:
        """Prove the caller may read this project, and name its storage scope.

        Written out here rather than shared, for the reason the style route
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

    return await _serve_style_document(
        request=request,
        project_id=project_id,
        tenant_token=tenant_token,
        style=style,
        source=source,
        remainder=path,
        kind="tilejson",
        if_none_match=if_none_match,
    )


@router.get("/basemap/{project_id}/{style}/{source}/tiles/{path:path}")
async def get_basemap_style_tile(
    project_id: uuid.UUID,
    style: str = Path(..., max_length=32),
    source: str = Path(..., max_length=16),
    path: str = Path(..., max_length=MAX_BASEMAP_ASSET_PATH_CHARS),
    if_none_match: Optional[str] = Header(default=None, alias="If-None-Match"),
    user: AuthUser = Depends(get_current_user),
) -> Response:
    """Proxy one tile of a source a style document named.

    The path arrives from the CLIENT -- MapLibre expanded ``{z}/{x}/{y}`` into
    it -- so it is re-resolved against the configured host and normalised
    before the upstream URL is rebuilt, exactly as the rewriting checked the
    template it came from. Nothing is trusted because this proxy emitted a
    template like it a moment ago.

    The pyramid is still range-checked. The coordinates are the LAST THREE path
    segments rather than their own route parameters here, because the rest of
    the path belongs to the source; checking them is what keeps a z=20 pyramid,
    roughly a trillion tiles, from being an unbounded fetch surface reachable by
    anyone holding ``ontology.data.read``.

    DO NOT "TIDY" THIS INTO TYPED ``{z}/{x}/{y}`` PARAMETERS. The catch-all is
    load bearing twice over, and both reasons are invisible from here:

    * the prefix is not knowable at configuration time. OpenFreeMap's tiles live
      under ``planet/20260802_080001_pt/``, a DATED BUILD SEGMENT that appears
      only inside the TileJSON, so a route that composed the upstream path from
      typed parameters would have to be told about it and would be wrong for
      every other source;
    * because that segment rides in the path, an upstream rebuild mints entirely
      new tile addresses, so a cache identity built from this remainder cannot
      serve last month's geometry under a reused key -- it misses and refills.
      Typed parameters would collapse every build onto one address and turn an
      upstream rebuild into stale tiles that surface months later as "the map is
      wrong in one region".
    """

    _validate_style_asset_path(style=style, source=source, path=path, kind="tiles")

    def authorize() -> str:
        """Prove the caller may read this project, and name its storage scope.

        Written out here rather than shared, for the reason the style route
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

    return await _serve_style_asset(
        project_id=project_id,
        tenant_token=tenant_token,
        style=style,
        source=source,
        remainder=path,
        kind="tiles",
        payload=_payload_for(path, _TILE_PAYLOADS),
        max_bytes=MAX_BASEMAP_TILE_BYTES,
        if_none_match=if_none_match,
    )


@router.get("/basemap/{project_id}/{style}/{source}/glyphs/{path:path}")
async def get_basemap_glyph_range(
    project_id: uuid.UUID,
    style: str = Path(..., max_length=32),
    source: str = Path(..., max_length=16),
    path: str = Path(..., max_length=MAX_BASEMAP_ASSET_PATH_CHARS),
    if_none_match: Optional[str] = Header(default=None, alias="If-None-Match"),
    user: AuthUser = Depends(get_current_user),
) -> Response:
    """Proxy one range of one font stack, as named by the style's ``glyphs``.

    A label is drawn from signed-distance-field glyphs the client fetches per
    256-codepoint range, which is why this is a route and not a single asset:
    without it the browser fetches from a font host the moment a map draws a
    name, which is the same disclosure a tile fetch is.
    """

    _validate_style_asset_path(style=style, source=source, path=path, kind="glyphs")

    def authorize() -> str:
        """Prove the caller may read this project, and name its storage scope.

        Written out here rather than shared, for the reason the style route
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

    return await _serve_style_asset(
        project_id=project_id,
        tenant_token=tenant_token,
        style=style,
        source=source,
        remainder=path,
        kind="glyphs",
        payload=_GLYPH_RANGE,
        max_bytes=MAX_BASEMAP_TILE_BYTES,
        if_none_match=if_none_match,
    )


@router.get("/basemap/{project_id}/{style}/{source}/sprite/{path:path}")
async def get_basemap_sprite(
    project_id: uuid.UUID,
    style: str = Path(..., max_length=32),
    source: str = Path(..., max_length=16),
    path: str = Path(..., max_length=MAX_BASEMAP_ASSET_PATH_CHARS),
    if_none_match: Optional[str] = Header(default=None, alias="If-None-Match"),
    user: AuthUser = Depends(get_current_user),
) -> Response:
    """Proxy a sprite sheet or its index, in either pixel ratio.

    MapLibre appends ``.json``, ``.png`` and the ``@2x`` marker to the sprite
    value itself, which is why the rewritten value is extensionless and all
    four spellings arrive here. The index is relayed rather than walked: it
    maps icon names to rectangles in the sheet and names no URL at all.
    """

    _validate_style_asset_path(style=style, source=source, path=path, kind="sprite")

    def authorize() -> str:
        """Prove the caller may read this project, and name its storage scope.

        Written out here rather than shared, for the reason the style route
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

    return await _serve_style_asset(
        project_id=project_id,
        tenant_token=tenant_token,
        style=style,
        source=source,
        remainder=path,
        kind="sprite",
        payload=_payload_for(path, _SPRITE_PAYLOADS),
        max_bytes=MAX_BASEMAP_SPRITE_BYTES,
        if_none_match=if_none_match,
    )


def _validate_tile_path(*, style: str, source: str, z: int, x: int, y: int) -> None:
    """Refuse a tile address before anything is looked up for it.

    Everything here is answerable from the path and from deployment settings,
    so it costs no database round trip and no upstream fetch. That ordering is
    the point: a z=20 pyramid is roughly a trillion tiles, and an unchecked
    coordinate is an unbounded fetch surface reachable by anyone that
    passes ``viewer``.

    Shared by both tile routes because it contains no proof of authority --
    only the shape of the request. The proofs stay in each route's own body.
    """

    if not _STYLE_RE.match(style):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="unknown basemap style",
        )
    if not _SOURCE_TOKEN_RE.match(source):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="malformed basemap source token",
        )
    # Range-check before the project lookup: the cheapest rejection first, and
    # an out-of-range coordinate is not a question about this project.
    limit = 1 << z
    if x >= limit or y >= limit:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"tile {x}/{y} is outside the {limit}x{limit} grid at zoom {z}",
        )
    # A level past what the style's source declares. Answered as a missing tile
    # rather than fetched and discovered: elevation sets in particular stop well
    # short of the proxy's own ceiling, and letting those requests through
    # spends a fetch slot and a rate-limit token per tile to be told 404 by the
    # source. The cache header on that response is what stops the browser from
    # asking again for the rest of the session.
    if z > _style_max_zoom(style):
        raise _missing_tile_response()


async def _serve_basemap_tile(
    *,
    project_id: uuid.UUID,
    tenant_token: str,
    style: str,
    source: str,
    z: int,
    x: int,
    y: int,
    payload: _TilePayload,
    if_none_match: Optional[str],
) -> Response:
    """Everything both tile routes do once the caller has been authorised.

    Config resolution, the source-token check, the allowlist check, both cache
    tiers, the rate limit, the upstream fetch and the response headers. Shared
    because the two payload classes differ in exactly two facts -- which content
    types the source may declare, and which media type is returned -- and every
    other line is a refusal that must not be able to drift between them.

    Deliberately not a route itself and deliberately not carrying the
    authorisation: access can be revoked mid-session, so the proofs run per
    tile at each route's own boundary, where the API surface contract reads
    them.
    """

    try:
        template, _encoding = _basemap_source(style)
        host = _validated_template_host(template)
    except BasemapConfigError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    # The client's token against the template resolved right now. Checked
    # before the allowlist, because a token that names a source this deployment
    # no longer serves is not a question about the current source's host.
    template_token = _source_token(template)
    if source != template_token:
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="the basemap tile source changed; reload the basemap configuration",
        )

    allowlist = await effective_basemap_allowlist(get_session, project_id)
    if host.lower().rstrip(".") not in allowlist:
        _log_host_not_allowlisted(project_id, host)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "the configured basemap host is not authorized by the deployment "
                "or project egress policy; an operator must correct the deployment"
            ),
        )

    # The SAME token the URL carries and ``/config`` handed out, so the server
    # cache and the browser cache are keyed on one identity rather than two
    # that can disagree. Keyed on the RESOLVED template, not the style label:
    # two styles configured with the same template are one tile set, and keying
    # on the label would give them two cache entries that miss each other, each
    # evicting a real tile from its slot. Aliases of one template collapse onto
    # one entry. An unconfigured style never reaches here at all -- it is
    # refused above -- so no caller can mint identities by inventing names.
    #
    # The payload class is in the identity for a different reason: it is the
    # only thing separating a request for this coordinate's image from a request
    # for its vector geometry. Without it, whichever route asked first would
    # fill the slot and the other would be served those bytes under its own
    # media type.
    identity = f"{template_token}/{payload.name}/{z}/{x}/{y}"
    cache_key = _tile_cache_key(tenant_token=tenant_token, project_id=project_id, identity=identity)
    memory_key = f"{cache_key}|{identity}"

    cached = _memory_cached_tile(memory_key)
    if cached is None:
        storage = _tile_cache_backend()
        if storage is not None:
            cached = await asyncio.to_thread(_cached_tile, storage, cache_key, identity)
        if cached is not None:
            _remember_tile(memory_key, cached)

    if cached is not None:
        body, etag = cached
    else:
        if _tile_is_known_missing(memory_key):
            raise _missing_tile_response()
        await _consume_rate_limit_token(project_id)
        url = template.replace("{z}", str(z)).replace("{x}", str(x)).replace("{y}", str(y))
        async with _fetch_semaphore:
            try:
                body, content_type = await fetch_public_url(
                    url,
                    timeout_seconds=BASEMAP_FETCH_TIMEOUT_SECONDS,
                    max_bytes=MAX_BASEMAP_TILE_BYTES,
                    headers={"User-Agent": BASEMAP_USER_AGENT},
                    # The pane fetches hundreds of tiles from one host in a
                    # burst, and a fresh TCP and TLS handshake per tile was
                    # measured at roughly 65 ms of the per-tile cost. The
                    # security reasoning for reuse is on ``egress.fetch``.
                    reuse_connections=True,
                )
            except UpstreamStatusError as exc:
                if _is_terminal_upstream_status(exc.status):
                    # The source does not have this tile and will not have it
                    # on the next pan either. Remember that, so the tiles the
                    # analyst can actually see are not queued behind refetches
                    # of a hole in the coverage.
                    _remember_missing_tile(memory_key)
                    raise _missing_tile_response() from exc
                logger.warning(
                    "basemap tile fetch failed for project %s: upstream %s",
                    project_id,
                    exc.status,
                )
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="basemap tile could not be fetched",
                ) from exc
            except EgressError as exc:
                logger.warning("basemap tile fetch refused for project %s: %s", project_id, exc)
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="basemap tile could not be fetched",
                ) from exc
            except httpx.HTTPError as exc:
                # A tile host that is merely down or slow is an upstream
                # failure, not a Lodge fault. Letting it escape as a 500 also
                # hands a traceback to any error reporter that captures frame
                # locals, and this frame holds the credentialed URL.
                logger.warning(
                    "basemap tile fetch failed for project %s: %s",
                    project_id,
                    type(exc).__name__,
                )
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="basemap tile could not be fetched",
                ) from exc
        # Against the PAYLOAD CLASS's set, not a shared one. A source that
        # answers a vector request with a PNG is misconfigured, and relaying
        # those bytes as ``application/vnd.mapbox-vector-tile`` from this API's
        # origin would be this proxy asserting something about them that it did
        # not check.
        if content_type.split(";", 1)[0].strip().lower() not in payload.upstream:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=(
                    f"basemap host returned {content_type or 'no content type'}, "
                    f"not a {payload.name} tile"
                ),
            )
        etag = hashlib.sha256(body).hexdigest()
        _remember_tile(memory_key, (body, etag))
        _schedule_durable_write(cache_key, identity, etag, body, payload.media_type)

    headers = {
        # Tiles for a fixed style and coordinate do not change in any way
        # that affects an analysis, so the browser is told to keep them and
        # the proxy is spared the request entirely.
        "Cache-Control": "private, max-age=604800",
        "ETag": f'"{etag}"',
        # The bytes come from a third party and are served from this API's
        # own origin, so the declared type must be the only type considered.
        # Every sibling binary route here does the same.
        "X-Content-Type-Options": "nosniff",
    }
    if _if_none_match_hit(if_none_match, etag):
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    return Response(content=body, media_type=payload.media_type, headers=headers)


# ---------------------------------------------------------------------------
# Style documents and the assets they name
# ---------------------------------------------------------------------------


class _StyleSet(NamedTuple):
    """What a style id and source token resolve to for one request.

    ``url`` is the configured style document, which is both the identity the
    token is checked against and the base every remainder is rebuilt under.
    """

    url: str
    host: str
    port: Optional[int]


# What a remainder may end in, per route. The host pin bounds WHICH host may be
# read; this bounds which files on it, so a style hosted beside a deployment
# manifest cannot be used to read that manifest.
#
# The two document routes are absent on purpose and are checked by SHAPE
# instead: a style document and a TileJSON are as often extensionless as
# ``.json`` -- OpenFreeMap serves ``/styles/liberty`` and ``/planet`` -- so a
# suffix list here would refuse the very documents the map is built on. What
# those routes must exclude is an ASSET reaching a route that parses JSON, and
# ``is_basemap_style_document_path`` is that test.
_ASSET_SUFFIXES: dict[str, tuple[str, ...]] = {
    "tiles": BASEMAP_STYLE_TILE_SUFFIXES,
    "glyphs": (BASEMAP_STYLE_GLYPH_SUFFIX,),
    "sprite": BASEMAP_STYLE_SPRITE_SUFFIXES,
}

# Bound on one glyph request's font stack. MapLibre asks for a comma-separated
# stack and falls back through it, so the value is client-controlled; without a
# bound it is a fetch surface whose length is decided by the caller and a cache
# identity that can be grown at will.
MAX_BASEMAP_FONTSTACK_CHARS = 256
MAX_BASEMAP_FONTSTACK_FONTS = 12
# A glyph range is a codepoint window, always ``start-end``. Anything else is a
# caller naming an arbitrary file under the ``.pbf`` suffix.
_GLYPH_RANGE_RE = re.compile(r"^[0-9]{1,7}-[0-9]{1,7}$")


def _validate_style_asset_path(*, style: str, source: str, path: str, kind: str) -> None:
    """Refuse a style-asset address before anything is looked up for it.

    Everything here is answerable from the path alone, so it costs no database
    round trip and no upstream fetch. Shared by all five routes because it
    contains no proof of authority, only the shape of the request; the proofs
    stay in each route's own body.
    """

    if not _STYLE_RE.match(style):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="unknown basemap style",
        )
    if not _SOURCE_TOKEN_RE.match(source):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="malformed basemap source token",
        )
    suffixes = _ASSET_SUFFIXES.get(kind)
    if suffixes is not None:
        if not path or not path.lower().endswith(suffixes):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"that is not a basemap {kind} path",
            )
    elif not path or not is_basemap_style_document_path(path):
        # A document route. An asset addressed through it would be parsed and
        # rewritten as JSON, so the shape test stands in for a suffix list that
        # cannot be written: these documents are commonly extensionless.
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"that is not a basemap {kind} path",
        )
    if kind == "tiles":
        _check_tile_pyramid(style=style, remainder=path)
    elif kind == "glyphs":
        _check_glyph_request(remainder=path)


def _check_glyph_request(*, remainder: str) -> None:
    """Bound the font stack and the codepoint range a glyph request names.

    Both arrive from the CLIENT: MapLibre expands ``{fontstack}`` and
    ``{range}`` out of the template this proxy emitted, and a caller may write
    anything there instead. The range is a codepoint window and nothing else,
    which is what stops the ``.pbf`` suffix from being a licence to name an
    arbitrary file; the stack is bounded in length and in how many fonts it
    lists, because it is otherwise a caller-sized upstream path and a
    caller-sized cache identity.
    """

    segments = remainder.split("/")
    if len(segments) < 2:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="a glyph path must name a font stack and a range",
        )
    fontstack, glyph_range = segments[-2], segments[-1].rsplit(".", 1)[0]
    if not _GLYPH_RANGE_RE.match(glyph_range):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="a glyph range must be a codepoint window such as 0-255",
        )
    if len(fontstack) > MAX_BASEMAP_FONTSTACK_CHARS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="that glyph font stack is too long",
        )
    if len(fontstack.split(",")) > MAX_BASEMAP_FONTSTACK_FONTS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="that glyph font stack names too many fonts",
        )


def _check_tile_pyramid(*, style: str, remainder: str) -> None:
    """Range-check the ``{z}/{x}/{y}`` a client expanded into a tile path.

    The coordinates are the last three segments, because everything before them
    belongs to the source's own layout. Refusing here is what keeps an
    unchecked coordinate from being an unbounded fetch surface: a z=20 pyramid
    is roughly a trillion tiles, and this route is reachable by anyone
    that passes ``viewer``.
    """

    segments = remainder.rsplit(".", 1)[0].split("/")
    if len(segments) < 3 or not all(segment.isdigit() for segment in segments[-3:]):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="a tile path must end in z/x/y coordinates",
        )
    z, x, y = (int(segment) for segment in segments[-3:])
    if z > MAX_BASEMAP_ZOOM:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"zoom {z} is past the {MAX_BASEMAP_ZOOM} this proxy serves",
        )
    limit = 1 << z
    if x >= limit or y >= limit:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"tile {x}/{y} is outside the {limit}x{limit} grid at zoom {z}",
        )
    # A level past what the style declares is answered as a missing tile rather
    # than fetched and discovered, for the reason ``_validate_tile_path``
    # states: the discovery costs a fetch slot and a rate-limit token per tile.
    if z > _style_max_zoom(style):
        raise _missing_tile_response()


def _payload_for(remainder: str, table: dict[str, _TilePayload]) -> _TilePayload:
    """The payload class a remainder's suffix names on its route.

    The suffix was already checked against the route's allowlist, so a miss
    here is a table and an allowlist that have drifted apart -- refused rather
    than defaulted, because a default would serve unknown bytes under a media
    type nobody chose.
    """

    lowered = remainder.lower()
    for suffix, payload in table.items():
        if lowered.endswith(suffix):
            return payload
    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail="that is not a basemap asset this proxy serves",
    )


def _basemap_style_document(style: str) -> Optional[str]:
    """The configured style-document URL for ``style``, or None.

    None means the style is a plain tile pyramid, which is the configuration
    this route family has always served and remains the default.

    A style configured BOTH ways is refused rather than resolved by precedence.
    The two carry different tile URLs under the same style name and the same
    ``/config`` response, so whichever lost would still be reachable through
    half the routes; an operator is better told to pick one than left with a
    pane whose tiles and whose style disagree about where the map comes from.
    """

    suffix = basemap_style_env_suffix(style)
    configured = (settings.basemap_style_urls.get(suffix) or "").strip()
    if not configured:
        return None
    if (settings.basemap_tile_templates.get(suffix) or "").strip():
        raise BasemapConfigError(
            f"basemap style '{style}' is configured both as a style document "
            f"({BASEMAP_STYLE_URL_ENV_PREFIX}_{suffix}) and as a tile template "
            f"({BASEMAP_TEMPLATE_ENV_PREFIX}_{suffix}); unset one of them"
        )
    return configured


def _validated_style_host(url: str) -> str:
    """Validate the configured style URL and return the host it names.

    The rules live in ``config_basemap_style.validate_basemap_style_url``,
    which the settings validator also calls, so a URL that reaches here has
    already been checked at config load. This is the translation of that error
    into this route's own, for the one case that gets past the load: a settings
    object built by hand in a test.
    """

    try:
        host = validate_basemap_style_url(url)
    except BasemapStyleConfigError as exc:
        raise BasemapConfigError(str(exc)) from exc
    return host


async def _resolve_style_set(*, project_id: uuid.UUID, style: str, source: str) -> _StyleSet:
    """Resolve the configured style, or raise the status the pane should see.

    Everything here is CONFIGURATION, deliberately: the caller's authorisation
    is proved at the route boundary by each route itself and is never made one
    call deep, because a proof this function made would be a proof the API
    surface contract could not read out of the route that answers the request.
    """

    try:
        url = _basemap_style_document(style)
        if url is None:
            raise BasemapConfigError(
                f"no style document is configured for basemap style '{style}'; set "
                f"{BASEMAP_STYLE_URL_ENV_PREFIX}_{basemap_style_env_suffix(style)} "
                "for this deployment"
            )
        host = validate_basemap_style_url(url)
    except (BasemapConfigError, BasemapStyleConfigError) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    # Checked before the allowlist: a token naming a style this deployment no
    # longer serves is not a question about the current style's host.
    if source != _source_token(url):
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="the basemap style changed; reload the basemap configuration",
        )

    allowlist = await effective_basemap_allowlist(get_session, project_id)
    if host.lower().rstrip(".") not in allowlist:
        _log_host_not_allowlisted(project_id, host)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "the configured basemap host is not authorized by the deployment "
                "or project egress policy; an operator must correct the deployment"
            ),
        )
    return _StyleSet(url=url, host=host, port=urlsplit(url).port)


def _style_proxy_base(request: Request, kind: str) -> str:
    """The URL prefix this style's rewritten URLs must be addressed under.

    Read off the REQUEST rather than composed from a constant, because the API
    is mounted under a prefix this module does not get to know. The LAST
    occurrence of the route's own marker is what is removed, so a deployment
    whose style is literally named ``style`` still derives its own base. A
    mismatch is a 500 rather than a guess: URLs emitted under a base this
    function did not recognise produce a map whose every request 404s in a way
    no operator could trace.
    """

    marker = f"/{kind}/"
    path = request.url.path
    index = path.rfind(marker)
    if index < 0:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="basemap style proxy could not derive its own base path",
        )
    return path[:index]


def _style_upstream_url(*, resolved: _StyleSet, remainder: str) -> str:
    try:
        return basemap_style_upstream_url(
            host=resolved.host,
            port=resolved.port,
            remainder=remainder,
        )
    except BasemapStyleUriError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="that path is not inside the configured basemap style",
        ) from exc


async def _serve_style_document(
    *,
    request: Request,
    project_id: uuid.UUID,
    tenant_token: str,
    style: str,
    source: str,
    remainder: str,
    kind: Literal["style", "tilejson"],
    if_none_match: Optional[str],
) -> Response:
    """Fetch, rewrite and serve one JSON document a style is built from.

    Shared by the style and TileJSON routes because they differ in exactly one
    thing -- which walk rewrites the parsed document -- and every other line is
    a refusal that must not be able to drift between them.

    Deliberately not a route itself and deliberately not carrying the
    authorisation: access can be revoked mid-session, so the proofs run per
    request at each route's own boundary, where the API surface contract reads
    them.
    """

    resolved = await _resolve_style_set(project_id=project_id, style=style, source=source)
    upstream = _style_upstream_url(resolved=resolved, remainder=remainder)
    proxy_base = _style_proxy_base(request, kind)

    # The proxy base is part of the identity because it is EMBEDDED in the
    # cached bytes: the same upstream document rewritten for two projects is
    # two different documents, and serving one under the other's key would hand
    # a project URLs pointing into another project's route.
    identity = f"{source}/{kind}/{remainder}|{proxy_base}"
    cache_key = _tile_cache_key(tenant_token=tenant_token, project_id=project_id, identity=identity)
    memory_key = f"{cache_key}|{identity}"

    cached = _memory_cached_tile(memory_key)
    if cached is None:
        storage = _tile_cache_backend()
        if storage is not None:
            cached = await asyncio.to_thread(_cached_tile, storage, cache_key, identity)
        if cached is not None:
            _remember_tile(memory_key, cached)

    if cached is not None:
        body, etag = cached
    else:
        raw = await _fetch_style_upstream(
            project_id=project_id,
            url=upstream,
            max_bytes=MAX_BASEMAP_STYLE_BYTES,
            payload=_STYLE_DOCUMENT,
            memory_key=memory_key,
            what=kind,
        )
        try:
            document = json.loads(raw)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"the basemap {kind} source returned a document that is not JSON",
            ) from exc
        if not isinstance(document, dict):
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"the basemap {kind} source returned a document that is not an object",
            )
        rewrite = rewrite_basemap_style if kind == "style" else rewrite_basemap_tilejson
        reasons = rewrite(
            document,
            base_url=upstream,
            host=resolved.host,
            proxy_base=proxy_base,
        )
        if reasons:
            # Once, with a count. Per URL this is a line per dropped icon on a
            # style pointing at a CDN, which buries everything else in the log.
            #
            # A dropped SOURCE is logged louder than a dropped icon, because the
            # two are not the same failure: an icon is cosmetic and a source is
            # a whole layer that will not draw. It is also the shape a LAYOUT
            # MISMATCH takes -- a real style using a source type or a url shape
            # this proxy does not handle -- so it is the line an operator needs
            # the first time a deployment is pointed at a live host, rather than
            # one more INFO among the icons.
            dropped_a_source = any(reason.startswith("source ") for reason in reasons)
            logger.log(
                logging.WARNING if dropped_a_source else logging.INFO,
                "basemap %s for project %s dropped %d urls; first: %s",
                kind,
                project_id,
                len(reasons),
                reasons[0],
            )
        _refuse_an_undrawable_document(kind=kind, document=document, project_id=project_id)
        body = json.dumps(document, separators=(",", ":")).encode("utf-8")
        etag = hashlib.sha256(body).hexdigest()
        _remember_tile(memory_key, (body, etag))
        _schedule_durable_write(cache_key, identity, etag, body, _STYLE_DOCUMENT.media_type)

    return _style_response(
        body=body,
        etag=etag,
        media_type=_STYLE_DOCUMENT.media_type,
        if_none_match=if_none_match,
    )


def _refuse_an_undrawable_document(*, kind: str, document: dict, project_id: uuid.UUID) -> None:
    """Refuse a rewritten document that has nothing left to draw.

    THIS IS THE ASSERTION THAT TURNS A SILENT BLANK MAP INTO A REPORTED
    FAILURE. Every URL in these documents is dropped rather than forwarded when
    it fails, which is right for one icon and catastrophic for all of them: a
    style whose every source was refused is still a VALID style document, so it
    is answered 200, MapLibre loads it happily and draws nothing, and the only
    trace is one log line an operator has no reason to be reading. That is
    exactly the failure that has no symptom pointing at its cause.

    So the whole-document case is separated from the per-URL case. Some sources
    dropped is a degraded map and is served. NO source left is not a map at all,
    and it is answered as the upstream failure it is, with a status the pane
    surfaces. The detail stays generic -- the reasons name upstream paths, which
    is topology -- and the log line above carries them for the operator.

    The most likely way to hit this is not an attack. It is the layout of a
    real style differing from what this proxy assumed, which is precisely what
    should fail loudly the first time a deployment points at a live host.
    """

    if kind == "style":
        sources = document.get("sources")
        if isinstance(sources, dict) and sources:
            return
    else:
        tiles = document.get("tiles")
        if isinstance(tiles, list) and tiles:
            return
    logger.warning(
        "basemap %s for project %s has no servable %s left after rewriting; refusing it",
        kind,
        project_id,
        "sources" if kind == "style" else "tile templates",
    )
    raise HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail=(
            f"the basemap {kind} source returned a document with nothing this "
            "proxy can serve; an operator should check the server log for the "
            "urls that were refused"
        ),
    )


async def _serve_style_asset(
    *,
    project_id: uuid.UUID,
    tenant_token: str,
    style: str,
    source: str,
    remainder: str,
    kind: str,
    payload: _TilePayload,
    max_bytes: int,
    if_none_match: Optional[str],
) -> Response:
    """Fetch and serve one opaque asset a style named: a tile, a glyph range, a sprite.

    Opaque is the whole difference from ``_serve_style_document``: none of these
    bytes name a further request, so they are relayed rather than walked. What
    they share with every other byte this module serves is the identity that
    pins them -- the source token, the route and the remainder -- so no request
    can be answered from a slot another one filled.

    No proxy base in the identity: these bytes carry no rewritten URLs, so the
    same upstream object is the same bytes for every project that may read it.
    """

    resolved = await _resolve_style_set(project_id=project_id, style=style, source=source)
    upstream = _style_upstream_url(resolved=resolved, remainder=remainder)

    identity = f"{source}/{kind}/{payload.name}/{remainder}"
    cache_key = _tile_cache_key(tenant_token=tenant_token, project_id=project_id, identity=identity)
    memory_key = f"{cache_key}|{identity}"

    cached = _memory_cached_tile(memory_key)
    if cached is None:
        storage = _tile_cache_backend()
        if storage is not None:
            cached = await asyncio.to_thread(_cached_tile, storage, cache_key, identity)
        if cached is not None:
            _remember_tile(memory_key, cached)

    if cached is not None:
        body, etag = cached
    else:
        body = await _fetch_style_upstream(
            project_id=project_id,
            url=upstream,
            max_bytes=max_bytes,
            payload=payload,
            memory_key=memory_key,
            what=kind,
        )
        etag = hashlib.sha256(body).hexdigest()
        _remember_tile(memory_key, (body, etag))
        _schedule_durable_write(cache_key, identity, etag, body, payload.media_type)

    return _style_response(
        body=body,
        etag=etag,
        media_type=payload.media_type,
        if_none_match=if_none_match,
    )


async def _fetch_style_upstream(
    *,
    project_id: uuid.UUID,
    url: str,
    max_bytes: int,
    payload: _TilePayload,
    memory_key: str,
    what: str,
) -> bytes:
    """Fetch one upstream object for a style, or raise the status the pane sees.

    Through ``fetch_public_url`` and nothing else, for the reason this module's
    docstring gives: that guard rejects private, loopback and link-local peers,
    re-authorises every redirect hop, and checks the CONNECTED PEER rather than
    a name resolved a moment earlier, which is the only thing that stops DNS
    rebinding.
    """

    if _tile_is_known_missing(memory_key):
        raise _missing_tile_response()
    await _consume_rate_limit_token(project_id)
    async with _fetch_semaphore:
        try:
            body, content_type = await fetch_public_url(
                url,
                timeout_seconds=BASEMAP_FETCH_TIMEOUT_SECONDS,
                max_bytes=max_bytes,
                headers={"User-Agent": BASEMAP_USER_AGENT},
                # One host, many objects in a burst. The security reasoning for
                # reuse is on ``egress.fetch``.
                reuse_connections=True,
            )
        except UpstreamStatusError as exc:
            if _is_terminal_upstream_status(exc.status):
                _remember_missing_tile(memory_key)
                raise _missing_tile_response() from exc
            logger.warning(
                "basemap %s fetch failed for project %s: upstream %s", what, project_id, exc.status
            )
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"the basemap {what} could not be fetched",
            ) from exc
        except EgressError as exc:
            logger.warning("basemap %s fetch refused for project %s: %s", what, project_id, exc)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"the basemap {what} could not be fetched",
            ) from exc
        except httpx.HTTPError as exc:
            # A host that is merely down is an upstream failure, not a Lodge
            # fault. Letting it escape as a 500 also hands a traceback to any
            # error reporter that captures frame locals, and this frame holds
            # the upstream URL.
            logger.warning(
                "basemap %s fetch failed for project %s: %s", what, project_id, type(exc).__name__
            )
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"the basemap {what} could not be fetched",
            ) from exc
    declared = content_type.split(";", 1)[0].strip().lower()
    if declared not in payload.upstream:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=(f"basemap host returned {declared or 'no content type'}, not a {payload.name}"),
        )
    return body


def _style_response(
    *, body: bytes, etag: str, media_type: str, if_none_match: Optional[str]
) -> Response:
    """The response every style route returns, cached like a tile.

    Immutable for a (source token, route, remainder): the token pins the
    RESOLVED style URL, so a configuration change mints new URLs rather than
    new bytes at old ones. That is the same contract the tile routes give, and
    it is why an edit to a style document a deployment does not control shows
    up on the next token rather than within the week.
    """

    headers = {
        "Cache-Control": "private, max-age=604800",
        "ETag": f'"{etag}"',
        # The bytes come from a third party and are served from this API's own
        # origin, so the declared type must be the only type considered.
        "X-Content-Type-Options": "nosniff",
    }
    if _if_none_match_hit(if_none_match, etag):
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    return Response(content=body, media_type=media_type, headers=headers)


def _log_host_not_allowlisted(project_id: uuid.UUID, host: str) -> None:
    """Name the refused host where only an operator can read it."""

    logger.info(
        "basemap host %s is not in the effective map policy for project %s",
        host,
        project_id,
    )


def _if_none_match_hit(header: Optional[str], etag: str) -> bool:
    """Whether ``If-None-Match`` already names this tile.

    Handles the comma list and the weak prefix a proxy may add. ``*`` matches
    anything, per RFC 9110: the caller is asking "unless it changed", and a
    tile that exists has not.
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


def _basemap_template(style: str) -> str:
    """Resolve the configured tile-URL template for ``style``.

    Deliberately deployment configuration rather than per-project data: the
    tile source is an infrastructure decision and its fixed host is authorized
    automatically for this proxy only. Nothing configured is the default, and
    it means no basemap.

    A style with no template of its own REFUSES. It deliberately does not fall
    back to the generic variable, which is what a style is asking for when it
    names itself: a fallback served ``dark_all`` tiles under a style called
    "light", and served light and dark the SAME source token, so the pane
    composited one source toward two opposite targets and produced a flat grey
    slab in one of them. A tile set is not interchangeable with another tile
    set, and the honest answer to an unconfigured style is to say which one is
    missing rather than to draw the wrong map.

    ``LODGE_BASEMAP_TILE_TEMPLATE`` still works, as the template for one
    explicit style named ``default``: a deployment with a single tile set
    configures that variable and its pane asks for that style. What it no
    longer is is a catch-all that answers for every name that matches
    ``_STYLE_RE``.

    Read from ``settings`` rather than from ``os.environ`` so that these
    templates are validated at config load like every other setting; the
    settings field is populated from the same variables.
    """

    templates = settings.basemap_tile_templates
    suffix = basemap_style_env_suffix(style)
    per_style = templates.get(suffix, "").strip()
    if per_style:
        return per_style
    if style == DEFAULT_BASEMAP_STYLE:
        generic = templates.get("", "").strip()
        if generic:
            return generic
    raise BasemapConfigError(
        f"no tile template is configured for basemap style '{style}'; set "
        f"{BASEMAP_TEMPLATE_ENV_PREFIX}_{suffix} for this deployment"
    )


def _basemap_source(style: str) -> tuple[str, Optional[BasemapTileEncoding]]:
    """The template a style resolves to, and the encoding it declares.

    One function because the two are not independently usable. An elevation
    style with a template and no encoding is not a partly-configured basemap
    that could draw something approximate: Terrain-RGB and Terrarium are both
    8-bit RGB PNGs of the same shape, and decoding one with the other's formula
    does not fail. It yields a landscape -- hills where there are none, a
    coastline in the wrong place, numbers a viewer has no reason to distrust.
    So the missing declaration is a refusal, reported exactly like a missing
    template and naming the variable the operator has to set.
    """

    template = _basemap_template(style)
    encoding = _basemap_encoding(style)
    if style == BASEMAP_TERRAIN_STYLE and encoding is None:
        raise BasemapConfigError(
            f"basemap style '{style}' has a tile template but does not declare how its "
            f"elevation is encoded; set {BASEMAP_ENCODING_ENV_PREFIX}_"
            f"{basemap_style_env_suffix(style)} to 'rgb' or 'terrarium'. The two are "
            "indistinguishable in the bytes, so guessing renders a plausible, wrong "
            "landscape rather than an error"
        )
    return template, encoding


def _basemap_encoding(style: str) -> Optional[BasemapTileEncoding]:
    """The elevation encoding a style declares, or None for imagery.

    Narrowed with a cast rather than re-checked: the settings validator has
    already constrained every value in this mapping to the closed set, and a
    second membership test here would be a second copy of the rule to keep in
    step with the first.
    """

    declared = settings.basemap_tile_encodings.get(basemap_style_env_suffix(style))
    return cast(Optional[BasemapTileEncoding], declared)


def _style_max_zoom(style: str) -> int:
    """The deepest level this style's source has, bounded by the proxy's own.

    Undeclared means "as deep as the proxy serves", which is the honest default
    for a general-purpose imagery set. The ``min`` is what makes a declaration
    only ever narrowing: a variable that claimed a deeper level than the route
    accepts would describe tiles no request could reach.
    """

    declared = settings.basemap_tile_max_zooms.get(basemap_style_env_suffix(style))
    if declared is None:
        return MAX_BASEMAP_ZOOM
    return min(declared, MAX_BASEMAP_ZOOM)


def _style_tile_size(style: str) -> int:
    """Edge length in pixels of one of this style's tiles.

    256 undeclared, which is what a slippy tile scheme means by default and
    what the overwhelming majority of sources serve.
    """

    return settings.basemap_tile_sizes.get(basemap_style_env_suffix(style), 256)


def _validated_template_host(template: str) -> str:
    """Validate the template and return the host it names.

    The rules live in ``config_platform.validate_basemap_tile_template``, which
    the settings validator also calls: a template that reaches here has already
    been checked at config load, and checking it again with a second copy of
    the rules is how the two answers drift. This function is the translation
    from that ``ValueError`` into this route's own config error, plus the
    reminder of what the rules deliberately do NOT cover.

    They do not screen the host against a private-address pattern list. That
    judgement belongs to ``fetch_public_url``, which makes it against the
    address actually connected to rather than against the spelling of the name;
    a hostname regex passes ``tiles.internal.example.com`` resolving to
    10.0.0.1 while looking like it did the check.
    """

    try:
        return validate_basemap_tile_template(template)
    except ValueError as exc:
        raise BasemapConfigError(str(exc)) from exc


@lru_cache(maxsize=8)
def _disk_tile_cache(root: str) -> LocalFilesystemBackend:
    """The on-disk tile tier for ``root``.

    Constructed DIRECTLY rather than through ``get_object_storage``, so none of
    the factory's wrappers apply. That is deliberate, wrapper by wrapper:
    encryption protects document bytes and these are public raster tiles from a
    third-party map host; the storage quota measures a tenant's durable
    footprint and a fixed-slot scratch cache is not part of it; tenant-scoping
    prefixes keys with the ambient tenant, which this key already carries and
    which a background write task must not have to inherit a contextvar to get
    right.

    The tree is created here rather than on first write, with mode 0700: it
    holds one deployment's tiles under per-project keys, and a tile path names
    the project and the viewport an analyst was looking at. On a shared host
    that is a directory listing worth reading, so it is not world-readable.
    A creation failure is not raised: the tier's whole contract is that a miss
    costs one refetch, and the put that follows will log and be swallowed the
    same way a full disk already is.

    Cached per root because resolving the root touches the filesystem and this
    is called on every tile. Constructing two backends for one root under a
    race is harmless: the object holds no state beyond the resolved path.
    """

    try:
        pathlib.Path(root).mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(root, 0o700)
    except OSError:
        logger.warning("basemap tile cache root %s could not be prepared", root, exc_info=True)
    return LocalFilesystemBackend(root)


def _tile_cache_root() -> str:
    """Where the disk tier keeps its slots.

    The default sits BESIDE ``storage_root``, not inside it. This is scratch
    that an operator is meant to be able to delete outright, and nesting it in
    the object-storage root puts a throwaway tree one ``rm -rf`` away from
    durable blobs -- which is also what the setting's own comment promised and
    the previous default contradicted.
    """

    configured = (settings.basemap_tile_cache_root or "").strip()
    if configured:
        return configured
    storage_root = pathlib.Path(settings.storage_root or "./data")
    return str(storage_root.parent / "basemap-tile-cache")


def _tile_cache_backend() -> Optional[ObjectStorageBackend]:
    """The tier that holds cached tiles, or None when there is no lower tier.

    A basemap tile is small, immutable for its (source, z, x, y), arrives by
    the hundred in a single gesture, and can be replaced at any time by one
    HTTP GET to the source. Remote object storage is the wrong tier for an
    object with that shape no matter which provider backs it: the read costs
    more than the refetch it avoids, so the cache makes the route slower.
    Tiles therefore default to the replica's own disk, in front of which the
    in-process byte cache answers a warm tile without touching either the disk
    or the source. Measured on this route with the object store configured for
    Azure Blob: cold tile p50 872 ms through object storage, 85 ms on disk,
    15 ms warm (the warm figure is the whole route, authorisation included).

    THIS CACHE IS PER REPLICA, AND THAT IS THE INTENDED DESIGN. Do not "fix" it
    back onto shared storage for consistency: there is no consistency to lose.
    A tile's bytes cannot disagree between replicas, because the identity in
    the cache key pins the source template as well as the coordinate, and a
    change of source mints a new token that invalidates every key at once (see
    ``_source_token``). The only cost of a per-replica miss is one ~240 ms
    upstream fetch on one replica, once, and both tiers then absorb the rest of
    that viewport. The cost of shared storage is a wide-area round trip on
    EVERY cold tile, on every replica, forever.

    ``object_storage`` remains available for a replica with no writable disk,
    and ``none`` for a read-only filesystem, but neither is the default: a
    deployment should not have to know this route exists to get a fast map.
    """

    tier = settings.basemap_tile_cache_tier
    if tier == "none":
        return None
    if tier == "object_storage":
        return get_object_storage()
    return _disk_tile_cache(_tile_cache_root())


def _tile_cache_key(*, tenant_token: str, project_id: uuid.UUID, identity: str) -> str:
    slot = int.from_bytes(hashlib.sha256(identity.encode("utf-8")).digest()[:4], "big")
    slot %= BASEMAP_CACHE_SLOTS
    return f"network-basemap-tiles/{tenant_token}/{project_id}/slot-{slot:05d}.bin"


def _encode_cache_blob(identity: str, etag: str, payload: bytes) -> bytes:
    """Frame the tile with the identity that owns the slot and its ETag.

    A direct-mapped slot can hold a different tile than the one being asked
    for. Storing the identity inside the blob is what turns that from a wrong
    tile into a cache miss.

    The ETag rides in the frame because it is a property of these bytes and
    never changes: recomputing sha256 over up to two megabytes on every cache
    hit is the same digest, paid again per tile per pan.
    """

    encoded = identity.encode("utf-8")
    return (
        _CACHE_MAGIC
        + struct.pack(">H", len(encoded))
        + encoded
        + etag.encode("ascii").ljust(_CACHE_ETAG_BYTES, b"0")[:_CACHE_ETAG_BYTES]
        + payload
    )


def _schedule_durable_write(
    cache_key: str, identity: str, etag: str, payload: bytes, media_type: str
) -> None:
    """Write a freshly fetched tile to the lower tier off the request path.

    The tile is already in the in-process cache by the time this is called, so
    the on-disk copy buys a warm start for the NEXT process, not this response.
    It stays off the request path anyway: back when this wrote to Azure Blob
    the put cost 0.8 to 3.9 seconds, which the analyst would have paid on top
    of the upstream fetch for a byte they already had.

    Writes in flight are bounded and the excess is dropped rather than queued:
    a dropped write costs one refetch after a restart, while an unbounded
    backlog of 2 MB payloads is a memory failure during exactly the tile storm
    that produced it.

    The framed blob is built INSIDE ``write``, past both of the guards that can
    discard it. Framing copies the whole tile, and doing it at the call site
    spent that copy on every tile of a zoom storm only to drop it when the
    in-flight cap was hit -- which is precisely when the process is under the
    most memory pressure.
    """

    storage = _tile_cache_backend()
    if storage is None:
        return

    if len(_pending_durable_writes) >= BASEMAP_MAX_PENDING_CACHE_WRITES:
        logger.debug(
            "basemap durable cache write dropped; %d already in flight",
            len(_pending_durable_writes),
        )
        return

    def frame_and_put() -> None:
        # Framed in the worker thread, not in the coroutine's argument list:
        # the copy is the size of the tile and the event loop is what a tile
        # storm is starving.
        storage.put(
            cache_key,
            _encode_cache_blob(identity, etag, payload),
            content_type=media_type,
        )

    async def write() -> None:
        try:
            await asyncio.to_thread(frame_and_put)
        except Exception:  # noqa: BLE001
            # A cache write failure is never a request failure: the response
            # went out long ago and the tile is still in memory.
            logger.warning("basemap tile cache write failed for %s", cache_key, exc_info=True)

    task = asyncio.get_running_loop().create_task(write())
    # Held so the loop does not garbage-collect a task nobody awaits.
    _pending_durable_writes.add(task)
    task.add_done_callback(_pending_durable_writes.discard)


def _memory_cached_tile(memory_key: str) -> Optional[tuple[bytes, str]]:
    """The tile's bytes and ETag from the in-process tier, or None.

    ``memory_key`` carries the durable key AND the identity that owns the
    durable slot, so a slot collision cannot resolve to the wrong tile here
    either: two tiles that share a slot are two distinct memory entries.
    """

    entry = _memory_cache.get(memory_key)
    if entry is None:
        return None
    _memory_cache.move_to_end(memory_key)
    return entry


def _remember_tile(memory_key: str, entry: tuple[bytes, str]) -> None:
    """Hold a tile in the process, evicting least-recently-served tiles.

    A tile larger than the whole budget is not held at all rather than
    emptying the cache to make room for one raster nobody asked for twice.
    """

    global _memory_cache_bytes

    payload = entry[0]
    if len(payload) > BASEMAP_MEMORY_CACHE_BYTES:
        return
    previous = _memory_cache.pop(memory_key, None)
    if previous is not None:
        _memory_cache_bytes -= len(previous[0])
    _memory_cache[memory_key] = entry
    _memory_cache_bytes += len(payload)
    while _memory_cache_bytes > BASEMAP_MEMORY_CACHE_BYTES:
        _, evicted = _memory_cache.popitem(last=False)
        _memory_cache_bytes -= len(evicted[0])


def _is_terminal_upstream_status(upstream_status: int) -> bool:
    """Whether asking the source for this tile again could give a different answer.

    Only 4xx counts, and not all of it: 408 and 429 are the source saying "not
    now", which is exactly the case where remembering the refusal would turn a
    momentary slow-down into a hole in the map that lasts ten minutes. A 5xx is
    the source being broken, which is also temporary. What remains is the
    source saying this tile is not something it serves.
    """

    return 400 <= upstream_status < 500 and upstream_status not in (408, 429)


def _missing_tile_response() -> HTTPException:
    """The answer for a tile the source does not have.

    404 rather than 502, because that is what it is, and MapLibre reads a 404
    as an empty tile and stops asking rather than retrying a gateway error. The
    cache header is what stops the BROWSER asking again too, and it matches the
    window the server remembers the miss for.
    """

    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="the basemap source has no tile at this coordinate",
        headers={"Cache-Control": f"private, max-age={int(BASEMAP_MISSING_TILE_TTL_SECONDS)}"},
    )


def _tile_is_known_missing(memory_key: str) -> bool:
    entry = _missing_tiles.get(memory_key)
    if entry is None:
        return False
    if entry <= time.monotonic():
        del _missing_tiles[memory_key]
        return False
    return True


def _remember_missing_tile(memory_key: str) -> None:
    _missing_tiles.pop(memory_key, None)
    _missing_tiles[memory_key] = time.monotonic() + BASEMAP_MISSING_TILE_TTL_SECONDS
    while len(_missing_tiles) > BASEMAP_MISSING_TILE_ENTRIES:
        _missing_tiles.popitem(last=False)


def _cached_tile(
    storage: ObjectStorageBackend, key: str, identity: str
) -> Optional[tuple[bytes, str]]:
    """The cached tile and its ETag, or None on any kind of miss."""

    try:
        blob = storage.get(key)
    except ObjectNotFoundError:
        return None
    except Exception:
        # A cache read failure is never a request failure. Log and refetch.
        logger.warning("basemap tile cache read failed for %s", key, exc_info=True)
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


async def _consume_rate_limit_token(project_id: uuid.UUID) -> None:
    """Spend one tile from the project's minute budget, or raise 429.

    Fixed window in Redis, the same algorithm and the same fail-open posture as
    ``modules/api_keys/rate_limit``: a Redis outage must not turn every pan
    into an error page, and the process-wide fetch semaphore still bounds
    in-flight upstream work while the counter is unavailable.

    Deliberately NOT an in-process bucket. With N API workers an in-process
    budget is N times the number it documents, which makes the limit a
    statement that is false in exactly the deployment it exists for.
    """

    try:
        from backend.core.clients.redis import get_redis

        client = get_redis()
    except Exception as exc:  # noqa: BLE001
        logger.warning("basemap rate limiter Redis unavailable: %s; admitting", exc)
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
        logger.warning("basemap rate limiter Redis pipe failed: %s; admitting", exc)
        return

    if count > BASEMAP_TILES_PER_MINUTE:
        retry_after = max(1, int(60 - (now - minute * 60)) + 1)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="basemap tile budget exhausted for this project; slow down",
            headers={
                "Retry-After": str(retry_after),
                "X-RateLimit-Limit": str(BASEMAP_TILES_PER_MINUTE),
                "X-RateLimit-Remaining": "0",
            },
        )


__all__ = [
    "BASEMAP_CACHE_SLOTS",
    "BASEMAP_MAX_CONCURRENT_FETCHES",
    "BASEMAP_MEMORY_CACHE_BYTES",
    "BASEMAP_MISSING_TILE_TTL_SECONDS",
    "BASEMAP_TERRAIN_STYLE",
    "BASEMAP_TILES_PER_MINUTE",
    "BASEMAP_USER_AGENT",
    "BasemapTileEncoding",
    "DEFAULT_BASEMAP_STYLE",
    "MAX_BASEMAP_TILE_BYTES",
    "MAX_BASEMAP_ZOOM",
    "router",
]
