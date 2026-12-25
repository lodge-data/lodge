"""Project raster overlays: publishing one, and which ones a reader may see.

An overlay is published by naming a project file that holds its image
(uploaded through the overlay route, or produced by a function or an
operation) together with where it lies and how it is drawn. Publishing under
a key that already exists replaces that overlay in place, which is how an
analysis re-run updates its map layer without the pane or an app changing
the id it asks for.

WHO MAY SEE ONE: an overlay discloses its file's pixels and, when bound, a
statement about its entity. So a reader sees it only when the file is live
and readable to them and the bound entity (folded onto its merge survivor)
is live and readable to them; anything else answers as if it did not exist.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import text
from sqlmodel import Session, col, or_, select

from backend.config import settings as app_settings
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_preflight import preflight_branch_writes
from backend.core.ops.audit_log import record_event
from backend.models.file_asset import FileAsset
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.geo_raster_overlays import GeoRasterOverlay
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.object_storage import get_object_storage, project_storage_scope
from backend.modules.ontology.geo.raster_overlay_image import (
    MERCATOR_MAX_LATITUDE,
    RasterOverlayImageError,
    cached_rendition,
    inspect_overlay_image,
    mercator_rendition,
    rendition_version,
)
from backend.modules.ontology.spatial.merged_identities import spatial_identity_fold
from backend.modules.permissions.data_access.operation_gate import (
    OperationRefused,
    require_operation,
)
from backend.modules.permissions.data_access.record_admission import hidden_ids

OVERLAY_KEY_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_BRANCH_REMEDY = "Map overlays are published from Main. Switch to Main and publish it there."


class RasterOverlayError(ValueError):
    """A publish request that cannot be honoured, with a reason a person can act on."""


class RasterOverlayNotFound(LookupError):
    """No overlay, file or entity the caller may address by that id."""


class RasterOverlayLegendStop(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    color: str = Field(pattern=r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
    label: str = Field(min_length=1, max_length=80)


class RasterOverlayLegend(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: Optional[str] = Field(default=None, max_length=80)
    stops: list[RasterOverlayLegendStop] = Field(min_length=1, max_length=24)


class RasterOverlaySettings(BaseModel):
    """Everything about an overlay except its pixels."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    label: str = Field(min_length=1, max_length=120)
    #: ``[west, south, east, north]`` in WGS84 degrees.
    bounds: tuple[float, float, float, float]
    opacity: float = Field(default=0.8, ge=0, le=1, allow_inf_nan=False)
    draw_order: int = Field(default=0, ge=-1000, le=1000)
    legend: Optional[RasterOverlayLegend] = None
    entity_id: Optional[uuid.UUID] = None

    @model_validator(mode="after")
    def _bounds_on_the_map(self) -> "RasterOverlaySettings":
        west, south, east, north = self.bounds
        if not all(value == value and abs(value) != float("inf") for value in self.bounds):
            raise ValueError("bounds must be finite numbers")
        if not (-180 <= west < east <= 180):
            raise ValueError(
                "bounds need -180 <= west < east <= 180; an image across the antimeridian "
                "must be published as two overlays"
            )
        if not (-MERCATOR_MAX_LATITUDE <= south < north <= MERCATOR_MAX_LATITUDE):
            raise ValueError(
                f"bounds need -{MERCATOR_MAX_LATITUDE} <= south < north <= "
                f"{MERCATOR_MAX_LATITUDE}, the latitudes a web map can draw"
            )
        return self


def parse_overlay_settings(raw: Any) -> RasterOverlaySettings:
    """Validate settings from a non-HTTP caller (a function output)."""

    try:
        return RasterOverlaySettings.model_validate(raw)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in error['loc']) or 'settings'}: {error['msg']}"
            for error in exc.errors()
        )
        raise RasterOverlayError(f"Map overlay settings are invalid: {problems}") from exc


def require_overlay_key(key: str) -> str:
    if not OVERLAY_KEY_PATTERN.fullmatch(key):
        raise RasterOverlayError(
            "Overlay keys are 1-64 lowercase letters, digits, hyphens or underscores, "
            "starting with a letter or digit"
        )
    if key in app_settings.geo_overlays:
        raise RasterOverlayError(
            f"'{key}' is a deployment overlay on this server; choose another key"
        )
    return key


def _read_file_bytes(file_asset: FileAsset) -> bytes:
    if not file_asset.blob_key or file_asset.blob_key == "pending" or file_asset.project_id is None:
        raise RasterOverlayNotFound("The overlay image has no stored bytes")
    with project_storage_scope(file_asset.tenant_id, file_asset.project_id):
        return get_object_storage().get(file_asset.blob_key)


def require_bound_entity(session: Session, project: Project, entity_id: uuid.UUID) -> uuid.UUID:
    """The entity an overlay may describe, as its merge survivor, or not found.

    Binding an overlay to a record is a statement about that record, so every
    publisher (an upload, a named file, a function output) must be able to see
    it and satisfy its write rules, and nothing is bound to an archived record.
    """

    fold = spatial_identity_fold(session, project_id=project.id, entity_ids=[entity_id])
    target = fold.of(entity_id)
    entity = session.get(Entity, target)
    if (
        entity is None
        or entity.project_id != project.id
        or entity.tenant_id != project.tenant_id
        or entity.archived_at is not None
        or hidden_ids(session, project.id, AssetKind.ENTITY, [target])
    ):
        raise RasterOverlayNotFound("Entity not found")
    try:
        require_operation(session, project.id, AssetKind.ENTITY, target, "write")
    except OperationRefused as exc:
        raise RasterOverlayNotFound("Entity not found") from exc
    return target


def require_overlay_writes_allowed(operation: str = "Publish a map overlay") -> None:
    """Refuse now, before any file is written, when the caller is in a branch."""

    preflight_branch_writes(
        operation=operation, writes=("geo_raster_overlays",), remedy=_BRANCH_REMEDY
    )


def upsert_raster_overlay(
    session: Session,
    *,
    project: Project,
    key: str,
    overlay_settings: RasterOverlaySettings,
    file_asset: FileAsset,
    entity_id: uuid.UUID | None,
    actor: AuthUser | None,
    actor_id: uuid.UUID | None,
    data: bytes | None = None,
    image_checked: bool = False,
    provenance: dict[str, Any] | None = None,
) -> GeoRasterOverlay:
    """Create or replace the overlay under ``key``; the caller commits.

    The image is checked from its bytes here, whichever path supplied the
    file, so a function output or an operation's file passes exactly the
    checks an upload does. ``entity_id`` is the bound entity as
    ``require_bound_entity`` resolved it for the publishing person, under that
    person's own access. ``data`` is the file's bytes when the caller
    already holds them, and ``image_checked`` says the caller already ran
    ``inspect_overlay_image`` on those bytes before storing them.
    """

    require_overlay_writes_allowed()
    require_overlay_key(key)
    if (
        file_asset.project_id != project.id
        or file_asset.tenant_id != project.tenant_id
        or file_asset.deleted_at is not None
    ):
        raise RasterOverlayNotFound("File not found")
    if not image_checked:
        try:
            inspect_overlay_image(data if data is not None else _read_file_bytes(file_asset))
        except RasterOverlayImageError as exc:
            raise RasterOverlayError(str(exc)) from exc
    # Two publishers of one key must not both see "absent" and both insert.
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))").bindparams(
            key=f"geo-raster-overlay:{project.id}:{key}"
        )
    )
    overlay = session.exec(
        select(GeoRasterOverlay)
        .where(col(GeoRasterOverlay.project_id) == project.id)
        .where(col(GeoRasterOverlay.key) == key)
    ).first()
    replaced_file_id = overlay.source_file_id if overlay is not None else None
    if overlay is None:
        overlay = GeoRasterOverlay(
            tenant_id=project.tenant_id, project_id=project.id, key=key, created_by=actor_id
        )
    west, south, east, north = overlay_settings.bounds
    overlay.label = overlay_settings.label
    overlay.source_file_id = file_asset.id
    overlay.entity_id = entity_id
    overlay.west, overlay.south, overlay.east, overlay.north = west, south, east, north
    overlay.opacity = overlay_settings.opacity
    overlay.draw_order = overlay_settings.draw_order
    overlay.legend = (
        overlay_settings.legend.model_dump() if overlay_settings.legend is not None else None
    )
    session.add(overlay)
    session.flush()
    record_event(
        session=session,
        event_type="geo.raster_overlay.publish",
        actor=actor,
        target_type="geo_raster_overlay",
        target_id=str(overlay.id),
        details={
            "project_id": str(project.id),
            "key": key,
            "source_file_id": str(file_asset.id),
            "replaced_file_id": str(replaced_file_id) if replaced_file_id else None,
            "entity_id": str(entity_id) if entity_id else None,
            **(provenance or {}),
        },
        required=True,
    )
    return overlay


def delete_raster_overlay(session: Session, *, project: Project, key: str, actor: AuthUser) -> None:
    """Remove the overlay under ``key``; its file stays a project file. Caller commits."""

    require_overlay_writes_allowed("Remove a map overlay")
    overlay = session.exec(
        select(GeoRasterOverlay)
        .where(col(GeoRasterOverlay.project_id) == project.id)
        .where(col(GeoRasterOverlay.key) == key)
    ).first()
    if overlay is None:
        raise RasterOverlayNotFound("Overlay not found")
    session.delete(overlay)
    record_event(
        session=session,
        event_type="geo.raster_overlay.delete",
        actor=actor,
        target_type="geo_raster_overlay",
        target_id=str(overlay.id),
        details={
            "project_id": str(project.id),
            "key": key,
            "source_file_id": str(overlay.source_file_id),
        },
        required=True,
    )


@dataclass(frozen=True)
class VisibleRasterOverlay:
    overlay: GeoRasterOverlay
    file_asset: FileAsset
    #: The bound entity as presented now (a merged-away id reads as its survivor).
    entity_id: uuid.UUID | None

    @property
    def image_version(self) -> str:
        return rendition_version(
            self.overlay.source_file_id, self.overlay.south, self.overlay.north
        )


def visible_raster_overlays(
    session: Session, project: Project, *, key: str | None = None
) -> list[VisibleRasterOverlay]:
    """The project's overlays this reader may see, lowest draw order first."""

    statement = (
        select(GeoRasterOverlay)
        .where(col(GeoRasterOverlay.project_id) == project.id)
        .where(col(GeoRasterOverlay.tenant_id).is_not_distinct_from(project.tenant_id))
        .order_by(col(GeoRasterOverlay.draw_order), col(GeoRasterOverlay.key))
    )
    if key is not None:
        statement = statement.where(col(GeoRasterOverlay.key) == key)
    rows = list(session.exec(statement).all())
    if not rows:
        return []
    file_ids = {row.source_file_id for row in rows}
    live_files = {
        file_asset.id: file_asset
        for file_asset in session.exec(
            select(FileAsset)
            .where(col(FileAsset.id).in_(file_ids))
            .where(col(FileAsset.project_id) == project.id)
            .where(col(FileAsset.deleted_at).is_(None))
        ).all()
    }
    readable_files = set(live_files) - hidden_ids(
        session, project.id, AssetKind.FILE, set(live_files)
    )

    bound = {row.entity_id for row in rows if row.entity_id is not None}
    readable_entities: set[uuid.UUID] = set()
    targets: dict[uuid.UUID, uuid.UUID] = {}
    if bound:
        fold = spatial_identity_fold(session, project_id=project.id, entity_ids=bound)
        targets = {entity_id: fold.of(entity_id) for entity_id in bound}
        live_entities = set(
            session.exec(
                select(Entity.id)
                .where(col(Entity.id).in_(set(targets.values())))
                .where(col(Entity.project_id) == project.id)
                .where(col(Entity.tenant_id).is_not_distinct_from(project.tenant_id))
                .where(or_(col(Entity.archived_at).is_(None), col(Entity.id).in_(fold.merged_away)))
            ).all()
        )
        readable_entities = live_entities - hidden_ids(
            session, project.id, AssetKind.ENTITY, live_entities
        )

    visible: list[VisibleRasterOverlay] = []
    for row in rows:
        if row.source_file_id not in readable_files:
            continue
        entity_id = targets.get(row.entity_id) if row.entity_id is not None else None
        if row.entity_id is not None and entity_id not in readable_entities:
            continue
        visible.append(
            VisibleRasterOverlay(
                overlay=row, file_asset=live_files[row.source_file_id], entity_id=entity_id
            )
        )
    return visible


def overlay_rendition(visible: VisibleRasterOverlay) -> bytes:
    """The overlay's Web Mercator PNG, from the cache or rendered now.

    Needs no session: call it after the visibility check's session closes, so
    a slow decode never holds a database connection.
    """

    return cached_rendition(
        visible.image_version,
        lambda: mercator_rendition(
            _read_file_bytes(visible.file_asset),
            south=visible.overlay.south,
            north=visible.overlay.north,
        ),
    )


__all__ = [
    "RasterOverlayError",
    "RasterOverlayLegend",
    "RasterOverlayLegendStop",
    "RasterOverlayNotFound",
    "RasterOverlaySettings",
    "VisibleRasterOverlay",
    "delete_raster_overlay",
    "overlay_rendition",
    "parse_overlay_settings",
    "require_bound_entity",
    "require_overlay_key",
    "require_overlay_writes_allowed",
    "upsert_raster_overlay",
    "visible_raster_overlays",
]
