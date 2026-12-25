"""Project-owned raster overlays for the geographic pane.

One row is one named image a project lays over its map: a modelled noise
contour, a terrain hillshade, a flood-depth grid. The pixels live in an
ordinary project file (``source_file_id``), so upload limits, malware
scanning, storage quota and file read rules all apply to it unchanged; this
row says where on the ground the image goes and how it is drawn.

Overlays are published map configuration and live on Main only: a branch
reads them and cannot write them (``MAIN_ONLY_PROJECT_TABLES``).
"""

from __future__ import annotations

import uuid
from typing import Any, Optional

from sqlalchemy import CheckConstraint, Column, ForeignKey, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class GeoRasterOverlay(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "geo_raster_overlays"
    __table_args__ = (
        UniqueConstraint("project_id", "key", name="uq_geo_raster_overlay_project_key"),
        CheckConstraint("opacity >= 0 AND opacity <= 1", name="ck_geo_raster_overlay_opacity"),
        CheckConstraint(
            "draw_order >= -1000 AND draw_order <= 1000",
            name="ck_geo_raster_overlay_draw_order",
        ),
        CheckConstraint(
            "west >= -180 AND east <= 180 AND west < east AND south >= -85.0511 "
            "AND north <= 85.0511 AND south < north",
            name="ck_geo_raster_overlay_bounds",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    #: Stable slug a pane, an app's ``initialView`` and a re-publishing
    #: analysis all address the overlay by.
    key: str = Field(max_length=64)
    label: str = Field(max_length=120)
    source_file_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("files.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    #: The ontology record the raster describes (a site, an analysis run).
    entity_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=True, index=True),
    )
    #: WGS84 edges of the image, which is a north-up longitude/latitude grid.
    west: float
    south: float
    east: float
    north: float
    opacity: float = Field(default=0.8)
    #: Stacking against the zones, which sit at 0: below zero paints under
    #: them, zero and above over them; higher is nearer the viewer.
    draw_order: int = Field(default=0)
    #: ``{"title": str | None, "stops": [{"color": "#rrggbb", "label": str}]}``
    #: or null for an overlay that needs no key (a hillshade).
    legend: Optional[dict[str, Any]] = Field(default=None, sa_column=Column(JSONB, nullable=True))
    created_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )


__all__ = ["GeoRasterOverlay"]
