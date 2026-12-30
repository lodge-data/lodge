"""Per-asset avatar upload, assignment, serving, and removal.

Three ways an image gets onto an asset, all landing in the same row:

- ``POST .../avatar`` with a file, when a person picks one
- ``POST .../avatar/from-url`` with a link, which the agent tool also uses
- an ontology property binding, resolved at read time rather than stored here

Serving is authenticated and tenant-scoped. Unlike the tenant branding logo,
which is deliberately public so the login page can render it, an asset avatar
can depict a person or a customer's internal record, so it is never readable
without access to the asset's project.
"""

from __future__ import annotations

import logging
import uuid
from datetime import timezone

import httpx
from fastapi import (
    APIRouter,
    Depends,
    File,
    Header,
    HTTPException,
    Query,
    Response,
    UploadFile,
    status,
)
from lodge_egress import EgressError, fetch_public_url
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from backend.api.auth import get_current_user
from backend.api.deps import (
    get_session,
    parse_actor,
    verify_asset_capability,
    verify_project_capability,
)
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.assets.avatars import (
    AVATAR_SOURCE_AGENT,
    AVATAR_SOURCE_PROPERTY,
    AVATAR_SOURCE_UPLOAD,
    AssetAvatarRead,
)
from backend.models.projects.projects import get_project_tenant_id
from backend.modules.assets.avatar_bindings import bound_image_urls
from backend.modules.assets.avatars import (
    AvatarError,
    avatar_serve_url,
    delete_avatar,
    get_avatar,
    set_avatar,
)
from backend.modules.assets.types import AssetKind
from backend.modules.object_storage import get_object_storage
from backend.modules.object_storage.base import ObjectNotFoundError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/assets", tags=["assets", "avatars"])


# The project a caller names, so the asset is looked up under that project's
# tenant. A caller with no tenant of its own (an operator) otherwise reads with
# none, and row security hides every tenant's assets from it.
NamedProject = Query(
    default=None,
    alias="project_id",
    description="The project the asset belongs to. Lodge checks access to it first.",
)


def _owning_project(
    session,
    asset_kind: str,
    asset_id: uuid.UUID,
    *,
    named_project_id: uuid.UUID | None,
    user: AuthUser,
) -> uuid.UUID:
    """Project owning the asset.

    A named project is checked before the lookup, which sets its tenant for the
    rest of the request. That check only scopes the lookup: the asset's own
    access check stays at each route boundary, where the API-surface contract
    can see it. An asset outside the named project is absent.

    The lookup itself stays under the caller's row security, as entity reads do
    (``owning_project_or_404``): an id the caller cannot see has no project.
    That is why a caller without a home tenant names the project, rather than
    the lookup reading past row security to find it.

    Fails closed. ``documents`` and ``files`` allow a NULL ``project_id``, so
    returning None here and letting callers write ``if project_id is not
    None: verify(...)`` would silently skip authorisation for exactly those
    rows. An asset nobody can be shown to own is treated as absent.
    """
    from backend.modules.assets.registry import resolve_asset_project

    if named_project_id is not None:
        verify_project_capability(
            session, named_project_id, user, "project.read", detail="Asset not found."
        )
    try:
        project_id = resolve_asset_project(session, asset_kind, asset_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Asset not found.") from exc
    if project_id is None or named_project_id not in (None, project_id):
        raise HTTPException(status_code=404, detail="Asset not found.")
    return project_id


def _read(avatar) -> AssetAvatarRead:
    return AssetAvatarRead(
        asset_kind=avatar.asset_kind,
        asset_id=avatar.asset_id,
        url=avatar_serve_url(avatar.asset_kind, avatar.asset_id),
        content_type=avatar.content_type,
        size_bytes=avatar.size_bytes,
        source=avatar.source,
        source_ref=avatar.source_ref,
        updated_at=avatar.updated_at,
    )


@router.post("/{asset_kind}/{asset_id}/avatar", response_model=AssetAvatarRead)
async def upload_asset_avatar(
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    file: UploadFile = File(...),
    named_project_id: uuid.UUID | None = NamedProject,
    user: AuthUser = Depends(get_current_user),
) -> AssetAvatarRead:
    """Attach an uploaded image to an asset (PNG/JPEG/WebP/SVG/GIF, max 5 MB).

    An API key with ``write:entities`` may upload an entity's picture. Pictures are not
    kept per branch, so a key working on one is refused instead of changing Main.
    """
    if user.api_key_id is not None and current_project_branch_id() is not None:
        raise HTTPException(
            status_code=409,
            detail=(
                "Pictures are not kept on branches. Upload it without a branch to set it on Main."
            ),
        )
    data = await file.read()
    with get_session() as session:
        project_id = _owning_project(
            session,
            asset_kind.value,
            asset_id,
            named_project_id=named_project_id,
            user=user,
        )
        verify_asset_capability(
            session,
            project_id=project_id,
            asset_kind=asset_kind,
            asset_id=asset_id,
            user=user,
            required_capability="project.read",
            detail="Asset not found.",
        )
        tenant_id = get_project_tenant_id(session, project_id)
        # The store is tenant-scoped and a system administrator carries no
        # ambient tenant: the asset's project names the tenant to write under.
        try:
            with tenant_scope(tenant_id):
                avatar = set_avatar(
                    session,
                    tenant_id=tenant_id,
                    project_id=project_id,
                    asset_kind=asset_kind.value,
                    asset_id=asset_id,
                    data=data,
                    content_type=file.content_type or "",
                    source=AVATAR_SOURCE_UPLOAD,
                    created_by=parse_actor(user),
                )
        except AvatarError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        session.commit()
        session.refresh(avatar)
        return _read(avatar)


class AvatarFromUrl(BaseModel):
    """Body for assigning an avatar from a published image.

    A body rather than a query parameter: an image link can itself be
    credentialed (a presigned object URL), and query strings end up in access
    logs and proxy history.
    """

    image_url: str


@router.post("/{asset_kind}/{asset_id}/avatar/from-url", response_model=AssetAvatarRead)
async def assign_asset_avatar_from_url(
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    body: AvatarFromUrl,
    named_project_id: uuid.UUID | None = NamedProject,
    user: AuthUser = Depends(get_current_user),
) -> AssetAvatarRead:
    """Attach an image already published on the web.

    The bytes are copied into object storage rather than the URL being stored:
    a remote link rots, and rendering it directly would leak every viewer's IP
    to whoever hosts it.
    """
    image_url = body.image_url
    data, content_type = await _fetch_remote_image(image_url)
    with get_session() as session:
        project_id = _owning_project(
            session,
            asset_kind.value,
            asset_id,
            named_project_id=named_project_id,
            user=user,
        )
        verify_asset_capability(
            session,
            project_id=project_id,
            asset_kind=asset_kind,
            asset_id=asset_id,
            user=user,
            required_capability="project.read",
            detail="Asset not found.",
        )
        tenant_id = get_project_tenant_id(session, project_id)
        try:
            with tenant_scope(tenant_id):
                avatar = set_avatar(
                    session,
                    tenant_id=tenant_id,
                    project_id=project_id,
                    asset_kind=asset_kind.value,
                    asset_id=asset_id,
                    data=data,
                    content_type=content_type,
                    source=AVATAR_SOURCE_AGENT,
                    source_ref=image_url,
                    created_by=parse_actor(user),
                )
        except AvatarError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        session.commit()
        session.refresh(avatar)
        return _read(avatar)


async def _fetch_remote_image(image_url: str) -> tuple[bytes, str]:
    """Download a remote image, refusing anything that points inward.

    The bytes are copied rather than the URL stored, so the guard runs once
    here instead of on every later render.
    """
    try:
        return await fetch_public_url(image_url)
    except EgressError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"Could not fetch the image: {exc}") from exc


@router.get("/{asset_kind}/{asset_id}/avatar")
async def serve_asset_avatar(
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    if_none_match: str | None = Header(default=None),
    named_project_id: uuid.UUID | None = NamedProject,
    user: AuthUser = Depends(get_current_user),
) -> Response:
    """Stream an asset's avatar.

    ``private`` caching: an avatar can depict a person or a customer record,
    so it must not be held by a shared proxy the way the tenant logo may be.

    Latency shape matters here: a workspace page mounts dozens of avatars at
    once, so every synchronous step (DB lookups, the blob download) runs in
    the threadpool — on the event loop, N concurrent avatar requests
    serialized behind each other's blocking I/O and the burst tail reached
    seconds. The ETag short-circuits the blob fetch entirely on revisit.
    """

    def _resolve() -> tuple[
        uuid.UUID, uuid.UUID | None, str | None, str | None, str | None, str | None
    ]:
        with get_session() as session:
            project_id = _owning_project(
                session,
                asset_kind.value,
                asset_id,
                named_project_id=named_project_id,
                user=user,
            )
            verify_asset_capability(
                session,
                project_id=project_id,
                asset_kind=asset_kind,
                asset_id=asset_id,
                user=user,
                required_capability="project.read",
                detail="Asset not found.",
            )
            tenant_id = get_project_tenant_id(session, project_id)
            avatar = get_avatar(
                session,
                tenant_id=tenant_id,
                asset_kind=asset_kind.value,
                asset_id=asset_id,
            )
            if avatar is not None:
                # Weak validator from row identity: changes whenever the
                # avatar is replaced, costs no blob read to compute.
                row_etag = (
                    f'W/"{int(avatar.updated_at.replace(tzinfo=timezone.utc).timestamp())}'
                    f'-{avatar.size_bytes}"'
                )
                return (
                    project_id,
                    tenant_id,
                    avatar.content_type,
                    avatar.object_key,
                    None,
                    row_etag,
                )
            # Nothing stored. An entity whose type binds an avatar property has
            # one waiting at a URL; resolve it here, then let the session go
            # before touching the network.
            resolved_bound_url = (
                bound_image_urls(session, project_id, [asset_id]).get(asset_id)
                if asset_kind == AssetKind.ENTITY
                else None
            )
            return project_id, tenant_id, None, None, resolved_bound_url, None

    (
        project_id,
        tenant_id,
        content_type,
        object_key,
        bound_url,
        etag,
    ) = await run_in_threadpool(_resolve)

    # isinstance guard: direct (non-HTTP) invocations in tests receive
    # FastAPI's Header default object rather than None.
    if etag is not None and isinstance(if_none_match, str) and if_none_match.strip() == etag:
        return Response(status_code=304, headers=_avatar_cache_headers(etag))

    if content_type is None:
        if not bound_url:
            raise HTTPException(status_code=404, detail="No avatar for this asset.")
        # Outside the session on purpose: a slow image host would otherwise
        # hold a pooled connection for the whole fetch timeout.
        stored = await _materialize_bound_avatar(
            tenant_id=tenant_id,
            project_id=project_id,
            asset_kind=asset_kind.value,
            asset_id=asset_id,
            image_url=bound_url,
        )
        if stored is None:
            raise HTTPException(status_code=404, detail="No avatar for this asset.")
        content_type, object_key = stored

    if object_key is None:
        raise HTTPException(status_code=404, detail="Avatar image not found.")

    def _load_object() -> bytes:
        with tenant_scope(tenant_id):
            return get_object_storage().get(object_key)

    try:
        data = await run_in_threadpool(_load_object)
    except ObjectNotFoundError:
        logger.warning(
            "asset %s/%s has an avatar row but no object at key %r",
            asset_kind.value,
            asset_id,
            object_key,
        )
        raise HTTPException(status_code=404, detail="Avatar image not found.")

    return Response(
        content=data,
        media_type=content_type,
        headers={
            **_avatar_cache_headers(etag),
            # An avatar is caller-supplied content served from Lodge's own
            # origin. Rendered through <img> an SVG cannot run script, but
            # navigating straight to this URL renders it as a *document*,
            # where it can -- and any project member can upload one, and the
            # agent can attach one it found while crawling. The sandbox and
            # null CSP make the response inert whichever way it is opened;
            # nosniff stops the browser second-guessing the declared type.
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
            "X-Content-Type-Options": "nosniff",
        },
    )


def _avatar_cache_headers(etag: str | None) -> dict[str, str]:
    """Private caching with revalidation.

    The weak ETag makes revalidation a 304 that never touches blob
    storage. Avatars change by full replacement (the row's updated_at
    moves), so the validator is exact.
    """
    headers = {
        # Same 1h private window as before this change (the URL is not
        # branch- or user-versioned, so a longer window would widen the
        # pre-existing shared-profile/branch-staleness exposure). The ETag
        # carries the performance win: revalidation is a 304 that never
        # touches blob storage.
        "Cache-Control": "private, max-age=3600",
    }
    if etag is not None:
        headers["ETag"] = etag
    return headers


async def _materialize_bound_avatar(
    *,
    tenant_id,
    project_id,
    asset_kind: str,
    image_url: str,
    asset_id: uuid.UUID,
) -> tuple[str, str] | None:
    """Fetch an ontology-bound image and store it as the asset's avatar.

    Returns ``(content_type, object_key)``, or ``None`` when the fetch or the
    image itself is unusable -- which simply means the asset keeps its kind
    mark. Failures are logged rather than raised: a rotted link on someone
    else's server must not turn an asset page into an error.

    Opens its own session *after* the network call so no pooled connection is
    held across a third-party fetch.
    """
    try:
        data, content_type = await fetch_public_url(image_url)
    except Exception as exc:  # noqa: BLE001 - see docstring
        logger.info(
            "avatar property for entity %s points at %r which did not load: %s",
            asset_id,
            image_url,
            exc,
        )
        return None

    with tenant_scope(tenant_id), get_session() as session:
        try:
            avatar = set_avatar(
                session,
                tenant_id=tenant_id,
                project_id=project_id,
                asset_kind=asset_kind,
                asset_id=asset_id,
                data=data,
                content_type=content_type,
                source=AVATAR_SOURCE_PROPERTY,
                source_ref=image_url,
            )
        except AvatarError as exc:
            logger.info("avatar property image for entity %s rejected: %s", asset_id, exc)
            return None
        session.commit()
        session.refresh(avatar)
        return avatar.content_type, avatar.object_key


@router.delete(
    "/{asset_kind}/{asset_id}/avatar",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
def remove_asset_avatar(
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    named_project_id: uuid.UUID | None = NamedProject,
    user: AuthUser = Depends(get_current_user),
) -> Response:
    """Remove an asset's avatar so it falls back to its kind mark."""
    with get_session() as session:
        project_id = _owning_project(
            session,
            asset_kind.value,
            asset_id,
            named_project_id=named_project_id,
            user=user,
        )
        verify_asset_capability(
            session,
            project_id=project_id,
            asset_kind=asset_kind,
            asset_id=asset_id,
            user=user,
            required_capability="project.read",
            detail="Asset not found.",
        )
        tenant_id = get_project_tenant_id(session, project_id)
        removed = delete_avatar(
            session,
            tenant_id=tenant_id,
            asset_kind=asset_kind.value,
            asset_id=asset_id,
        )
        if not removed:
            raise HTTPException(status_code=404, detail="No avatar for this asset.")
        session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


__all__ = ["router"]
