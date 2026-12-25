"""Publishing project raster overlays, and serving their images.

An overlay is published under a key, either by uploading its image here
(the same limits and checks as a project file upload) or by naming a file
the project already holds, such as an analysis function's or an operation's
output. Publishing an existing key replaces it in place. The catalogue that
lists overlays for the pane is ``geo_overlays.list_geo_overlays``.

The image route serves the overlay's Web Mercator rendition under a URL that
names the exact source file and latitudes, so the response is immutable.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile, status
from pydantic import ValidationError

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.api.files.access import readable_file_or_404
from backend.api.files.common import size_label
from backend.api.network.geo_overlays import GeoImageOverlayRead, project_overlay_read
from backend.config import settings
from backend.core.auth.base import AuthUser
from backend.core.auth.file_creation import verify_file_creation
from backend.core.files import create_file_asset
from backend.core.ontology.branch_scope import BranchScopeViolation
from backend.models.file_asset import FileAsset
from backend.models.projects.projects import Project
from backend.modules.object_storage import ObjectNotFoundError, ObjectStorageError
from backend.modules.object_storage.quota import FreeStorageLimitReached
from backend.modules.ontology.geo.raster_overlay_image import (
    RasterOverlayImageError,
    inspect_overlay_image,
)
from backend.modules.ontology.geo.raster_overlays import (
    RasterOverlayError,
    RasterOverlayNotFound,
    RasterOverlaySettings,
    delete_raster_overlay,
    overlay_rendition,
    require_bound_entity,
    require_overlay_key,
    require_overlay_writes_allowed,
    upsert_raster_overlay,
    visible_raster_overlays,
)

router = APIRouter()


class GeoRasterOverlayFromFile(RasterOverlaySettings):
    """Publish an overlay from a file the project already holds."""

    file_id: uuid.UUID


@contextmanager
def _http_errors() -> Iterator[None]:
    """One mapping from the overlay module's refusals to HTTP answers."""

    try:
        yield
    except BranchScopeViolation as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except (RasterOverlayError, RasterOverlayImageError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (RasterOverlayNotFound, ObjectNotFoundError) as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found") from exc
    except FreeStorageLimitReached:
        raise
    except ObjectStorageError as exc:
        raise HTTPException(status_code=503, detail="File storage unavailable") from exc


def _project_or_404(session, project_id: uuid.UUID) -> Project:
    project = session.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return project


def _admit_publish(
    session, *, project: Project, overlay_id: str, overlay_settings: RasterOverlaySettings
) -> uuid.UUID | None:
    """Every refusal that does not need the image, before any file is written.

    Returns the bound entity as its merge survivor, checked under the caller's
    own access.
    """

    with _http_errors():
        require_overlay_writes_allowed()
        require_overlay_key(overlay_id)
        if overlay_settings.entity_id is None:
            return None
        return require_bound_entity(session, project, overlay_settings.entity_id)


def _publish(
    session,
    *,
    project: Project,
    overlay_id: str,
    overlay_settings: RasterOverlaySettings,
    entity_id: uuid.UUID | None,
    file_asset: FileAsset,
    user: AuthUser,
    data: bytes | None = None,
    image_checked: bool = False,
) -> GeoImageOverlayRead:
    """Upsert, commit, and answer with the overlay as the catalogue lists it."""

    with _http_errors():
        upsert_raster_overlay(
            session,
            project=project,
            key=overlay_id,
            overlay_settings=overlay_settings,
            entity_id=entity_id,
            file_asset=file_asset,
            actor=user,
            actor_id=parse_actor(user),
            data=data,
            image_checked=image_checked,
        )
    session.commit()
    published = visible_raster_overlays(session, project, key=overlay_id)
    if not published:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Overlay not found")
    return project_overlay_read(published[0])


@router.post("/geo/overlays/{project_id}/{overlay_id}/upload", response_model=GeoImageOverlayRead)
def upload_geo_raster_overlay(
    project_id: uuid.UUID,
    overlay_id: str,
    image: UploadFile = File(...),
    overlay_settings: str = Form(..., alias="settings", max_length=16_384),
    user: AuthUser = Depends(get_current_user),
) -> GeoImageOverlayRead:
    """Upload a PNG or WebP and publish it as the overlay ``overlay_id``.

    ``settings`` is the overlay's JSON settings (label, bounds, opacity,
    draw_order, legend, entity_id). The image becomes an ordinary project
    file first, under the same checks as any upload.
    """

    try:
        parsed = RasterOverlaySettings.model_validate_json(overlay_settings)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=exc.errors(include_url=False, include_context=False, include_input=False),
        ) from exc
    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.data.write")
        verify_file_creation(session, project_id, user)
        verify_project_irb_active(
            session, project_id, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
        verify_project_export_controls(
            session, project_id, user, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
        project = _project_or_404(session, project_id)
        entity_id = _admit_publish(
            session, project=project, overlay_id=overlay_id, overlay_settings=parsed
        )
        # One byte past the limit is enough to know it is over; reading the
        # rest would only spend memory on a refusal.
        data = image.file.read(settings.max_upload_bytes + 1)
        if not data:
            raise HTTPException(status_code=400, detail="Uploaded image is empty")
        if len(data) > settings.max_upload_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"File too large (max {size_label(settings.max_upload_bytes)})",
            )
        with _http_errors():
            checked = inspect_overlay_image(data)
        filename = Path(image.filename or f"{overlay_id}.png").name or f"{overlay_id}.png"
        file_asset = create_file_asset(
            session,
            project_id=project_id,
            tenant_id=project.tenant_id,
            created_by=parse_actor(user),
            data=data,
            filename=filename,
            content_type=checked.content_type,
            name=parsed.label,
            metadata={"source": "geo_raster_overlay", "overlay_key": overlay_id},
        )
        return _publish(
            session,
            project=project,
            overlay_id=overlay_id,
            overlay_settings=parsed,
            entity_id=entity_id,
            file_asset=file_asset,
            user=user,
            data=data,
            image_checked=True,
        )


@router.put("/geo/overlays/{project_id}/{overlay_id}", response_model=GeoImageOverlayRead)
def put_geo_raster_overlay(
    project_id: uuid.UUID,
    overlay_id: str,
    body: GeoRasterOverlayFromFile,
    user: AuthUser = Depends(get_current_user),
) -> GeoImageOverlayRead:
    """Create or replace the overlay ``overlay_id`` from a project file.

    This is how an analysis publishes its output raster: a function or an
    operation writes the image as a project file, and this names it.
    """

    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.data.write")
        verify_project_export_controls(
            session, project_id, user, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
        project = _project_or_404(session, project_id)
        entity_id = _admit_publish(
            session, project=project, overlay_id=overlay_id, overlay_settings=body
        )
        # Publishing a file shows its pixels to everyone who can read the
        # overlay, so the publisher must be able to read its bytes.
        file_asset = readable_file_or_404(session, project_id, body.file_id, user)
        return _publish(
            session,
            project=project,
            overlay_id=overlay_id,
            overlay_settings=body,
            entity_id=entity_id,
            file_asset=file_asset,
            user=user,
        )


@router.delete("/geo/overlays/{project_id}/{overlay_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_geo_raster_overlay(
    project_id: uuid.UUID,
    overlay_id: str,
    user: AuthUser = Depends(get_current_user),
) -> Response:
    """Stop publishing the overlay; its image stays a project file."""

    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.data.write")
        verify_project_export_controls(
            session, project_id, user, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
        project = _project_or_404(session, project_id)
        # An overlay the caller cannot see is not one they can learn exists
        # by deleting it.
        if not visible_raster_overlays(session, project, key=overlay_id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Overlay not found")
        with _http_errors():
            delete_raster_overlay(session, project=project, key=overlay_id, actor=user)
        session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/geo/overlays/{project_id}/{overlay_id}/image/{version}.png")
def get_geo_raster_overlay_image(
    project_id: uuid.UUID,
    overlay_id: str,
    version: str,
    user: AuthUser = Depends(get_current_user),
) -> Response:
    """The overlay's image, warped so its rows land on their latitudes."""

    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.data.read")
        verify_project_export_controls(
            session, project_id, user, operation=ProjectPolicyOperation.ASSET_READ_CONTENT
        )
        project = _project_or_404(session, project_id)
        visible = next(iter(visible_raster_overlays(session, project, key=overlay_id)), None)
        if visible is None or visible.image_version != version:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Overlay not found")
    # Rendered after the session closes: a cold decode of a large image must
    # not hold a database connection.
    with _http_errors():
        body = overlay_rendition(visible)
    return Response(
        content=body,
        media_type="image/png",
        headers={
            # Private: the bytes are a project's data. Immutable: the URL names
            # the exact rendition, so a replaced image is a different URL.
            "Cache-Control": "private, max-age=31536000, immutable",
            "X-Content-Type-Options": "nosniff",
        },
    )


__all__ = ["router"]
