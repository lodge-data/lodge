"""The two routes that start a public app: its manifest and its bundle.

``GET /public-apps/{token}`` names what to run (the bundle's address and hash,
the app's CSS and theme, the reads it may make). It may be stored by any cache
but is revalidated on every load (``public, no-cache`` with an ``ETag``), so a
republish or a revoke takes effect on the next visit.
``GET /public-apps/{token}/bundle/{sha256}`` serves the compiled JavaScript,
immutable by construction: its address names its content.

Any failure of either route is the same 404. Refusals on the manifest are
audited (``audit``); served responses are counted.
"""

from __future__ import annotations

import asyncio
import base64
import gzip
import json
import re
import threading
from collections import OrderedDict
from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel

from backend.api.deps import get_session
from backend.api.ontology.read_cache import accepts_gzip_header
from backend.api.public_apps.audit import PUBLIC_APP_RESPONSES
from backend.api.public_apps.badge_read import PublicAppBadgeRead, badge_read
from backend.api.public_apps.caching import body_etag, cache_headers
from backend.api.public_apps.catalog import public_read_routes
from backend.api.public_apps.operations import operation_routes
from backend.api.public_apps.scope import (
    PUBLIC_HEADERS,
    PublicAppRequest,
    admitted_public_app,
    audited_public_app,
    public_not_found,
)
from backend.modules.ontology.read_cache.identity import etag_matches
from backend.modules.public_apps import publication_bundle, publication_presentation
from backend.modules.public_apps.access import ACCESS_LINK, ACCESS_SIGNED_IN, LODGE_ISSUED_MODES
from backend.modules.public_apps.service import APP_KIND_HOSTED

router = APIRouter(prefix="/public-apps", tags=["public-apps"])

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_IMMUTABLE = "public, max-age=31536000, immutable"
_PRIVATE_IMMUTABLE = "private, max-age=31536000, immutable"
#: Process memory for gzip bundles; the content never changes, so no expiry.
_BUNDLE_CACHE_BYTES = 64 * 1024 * 1024


class PublicAppBundleRef(BaseModel):
    url: str
    sha256: str
    #: The hash in subresource-integrity form.
    integrity: str


class PublicAppRoute(BaseModel):
    method: str
    #: The public path, under ``/api/public-apps/{token}``.
    path: str
    #: The signed-in path the SDK and the embedded network pane request.
    source_path: str


class PublicAppAccess(BaseModel):
    """Who may open the app, and where its users sign in."""

    #: ``link`` (anyone with the link), ``signed_in`` (the app's own users),
    #: ``guest_link`` (invited guests) or ``organization`` (the app tenant's
    #: members, signed in to Lodge).
    mode: str
    #: Where the hosted page sends a user without a valid token.
    sign_in_url: str | None = None
    #: Origins that may frame the hosted page and hand it a token.
    embed_origins: list[str] = []


class PublicAppManifest(BaseModel):
    name: str
    revision: int
    bundle: PublicAppBundleRef
    css: str
    theme: dict[str, Any]
    routes: list[PublicAppRoute]
    operation_routes: list[PublicAppRoute]
    access: PublicAppAccess
    #: The "Built with Lodge" badge; ``None`` when the app's managers hid it.
    badge: PublicAppBadgeRead | None = None


def access_of(app: PublicAppRequest) -> PublicAppAccess:
    policy = app.scope.sign_in
    if app.scope.mode in LODGE_ISSUED_MODES:
        return PublicAppAccess(mode=app.scope.mode)
    if policy is None:
        return PublicAppAccess(mode=ACCESS_LINK)
    return PublicAppAccess(
        mode=ACCESS_SIGNED_IN,
        sign_in_url=policy.sign_in_url,
        embed_origins=list(policy.embed_origins),
    )


class _BundleBytes:
    """Gzip bundles by (publication, hash), bounded by bytes, least recently used out."""

    def __init__(self, budget: int) -> None:
        self._budget = budget
        self._used = 0
        self._entries: OrderedDict[tuple[str, str], bytes] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: tuple[str, str]) -> bytes | None:
        with self._lock:
            body = self._entries.get(key)
            if body is not None:
                self._entries.move_to_end(key)
            return body

    def put(self, key: tuple[str, str], body: bytes) -> None:
        if len(body) > self._budget:
            return
        with self._lock:
            if key in self._entries:
                return
            self._entries[key] = body
            self._used += len(body)
            while self._used > self._budget:
                _, evicted = self._entries.popitem(last=False)
                self._used -= len(evicted)


_bundles = _BundleBytes(_BUNDLE_CACHE_BYTES)


def _hosted_bundle(app: PublicAppRequest) -> tuple[int, str]:
    """The revision and bundle hash of a hosted app; an external app has neither (404)."""

    scope = app.scope
    if scope.kind != APP_KIND_HOSTED or scope.revision is None or scope.bundle_sha256 is None:
        raise public_not_found()
    return scope.revision, scope.bundle_sha256


def _manifest(app: PublicAppRequest) -> PublicAppManifest:
    scope = app.scope
    revision, bundle_sha256 = _hosted_bundle(app)
    with app.read_scope(), get_session() as session:
        css, theme, _logo = publication_presentation(session, scope.publication_id)
        badge = badge_read(session, scope)
    return PublicAppManifest(
        name=scope.display_name,
        revision=revision,
        bundle=PublicAppBundleRef(
            url=f"/api/public-apps/{app.token}/bundle/{bundle_sha256}",
            sha256=bundle_sha256,
            integrity="sha256-" + base64.b64encode(bytes.fromhex(bundle_sha256)).decode(),
        ),
        css=css,
        theme=theme,
        routes=[PublicAppRoute(**route) for route in public_read_routes()],
        operation_routes=[PublicAppRoute(**route) for route in operation_routes()],
        access=access_of(app),
        badge=badge,
    )


@router.get("/{token}", response_model=PublicAppManifest, operation_id="public_app_manifest")
async def public_app_manifest(
    request: Request,
    app: PublicAppRequest = Depends(audited_public_app),
) -> Response:
    """What a hosted app runs. Any unusable link is a 404; a signed-in app's
    link without a valid end-user token is a 401 naming where to sign in."""

    manifest = await asyncio.to_thread(_manifest, app)
    body = json.dumps(
        manifest.model_dump(mode="json"), separators=(",", ":"), sort_keys=True
    ).encode()
    etag = body_etag(body)
    headers = {
        **PUBLIC_HEADERS,
        "ETag": etag,
        **cache_headers(signed_in=app.requires_sign_in, public_policy="public, no-cache"),
    }
    PUBLIC_APP_RESPONSES.labels("manifest", "served").inc()
    if etag_matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=304, headers=headers)
    return Response(content=body, media_type="application/json", headers=headers)


def _load_bundle(app: PublicAppRequest, sha256: str) -> bytes | None:
    key = (str(app.scope.publication_id), sha256)
    cached = _bundles.get(key)
    if cached is not None:
        return cached
    with app.read_scope(), get_session() as session:
        row = publication_bundle(session, publication_id=app.scope.publication_id, sha256=sha256)
        body = bytes(row.gzip_body) if row is not None else None
    if body is not None:
        _bundles.put(key, body)
    return body


@router.get(
    "/{token}/bundle/{sha256}",
    response_class=Response,
    responses={200: {"content": {"text/javascript": {}}}},
    operation_id="public_app_bundle",
)
async def public_app_bundle(
    sha256: str,
    request: Request,
    app: PublicAppRequest = Depends(admitted_public_app),
) -> Response:
    """The compiled app. Immutable: the address names the content."""

    _hosted_bundle(app)
    if not _SHA256.fullmatch(sha256):
        raise public_not_found()
    body = await asyncio.to_thread(_load_bundle, app, sha256)
    if body is None:
        raise public_not_found()
    etag = f'"{sha256}"'
    headers = {
        **PUBLIC_HEADERS,
        "ETag": etag,
        # Content-addressed, so a browser may keep it; a signed-in app's bundle
        # is still never left in a shared cache.
        "Cache-Control": _PRIVATE_IMMUTABLE if app.requires_sign_in else _IMMUTABLE,
        "Vary": cache_headers(signed_in=app.requires_sign_in, public_policy=_IMMUTABLE)["Vary"],
        # Opened directly, the bytes are inert text in an empty sandbox.
        "Content-Security-Policy": "default-src 'none'; sandbox",
    }
    PUBLIC_APP_RESPONSES.labels("bundle", "served").inc()
    if etag_matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=304, headers=headers)
    media_type = "text/javascript; charset=utf-8"
    if accepts_gzip_header(request.headers.get("accept-encoding", "")):
        return Response(
            content=body,
            media_type=media_type,
            headers={**headers, "Content-Encoding": "gzip"},
        )
    # Up to 20 MB of inflate: off the event loop.
    plain = await asyncio.to_thread(gzip.decompress, body)
    return Response(content=plain, media_type=media_type, headers=headers)


__all__ = ["PublicAppAccess", "PublicAppManifest", "access_of", "router"]
