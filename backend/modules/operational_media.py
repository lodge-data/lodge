"""Validated metadata for project-owned operational media."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field, model_validator

MediaRole = Literal["single", "before", "after", "preview"]
MediaSourceClass = Literal["observed", "imported", "inferred", "simulated"]


class OperationalMediaMetadata(BaseModel):
    """Human and geospatial context stored with complete media bytes."""

    caption: str | None = Field(default=None, max_length=2000)
    captured_at: datetime | None = None
    source_label: str | None = Field(default=None, max_length=300)
    source_class: MediaSourceClass = "imported"
    role: MediaRole = "single"
    collection_id: str | None = Field(default=None, max_length=120)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    footprint: list[tuple[float, float]] | None = None

    @model_validator(mode="after")
    def validate_location(self) -> OperationalMediaMetadata:
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must be supplied together")
        if self.footprint is not None:
            if len(self.footprint) < 3 or len(self.footprint) > 500:
                raise ValueError("footprint must contain between 3 and 500 points")
            for longitude, latitude in self.footprint:
                if not -180 <= longitude <= 180 or not -90 <= latitude <= 90:
                    raise ValueError("footprint coordinates are outside valid bounds")
        if self.role in {"before", "after"} and not self.collection_id:
            raise ValueError("before and after images require a collection id")
        return self

    def storage_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude_none=True)


def parse_operational_media_metadata(
    *,
    caption: str | None,
    captured_at: datetime | None,
    source_label: str | None,
    source_class: str | None,
    role: str | None,
    collection_id: str | None,
    latitude: float | None,
    longitude: float | None,
    footprint_json: str | None,
) -> OperationalMediaMetadata | None:
    """Parse optional multipart fields into one governed metadata value."""

    supplied = any(
        value not in (None, "")
        for value in (
            caption,
            captured_at,
            source_label,
            source_class,
            role,
            collection_id,
            latitude,
            longitude,
            footprint_json,
        )
    )
    if not supplied:
        return None
    footprint: Any = None
    if footprint_json:
        if len(footprint_json) > 50_000:
            raise HTTPException(status_code=422, detail="Footprint is too large")
        try:
            footprint = json.loads(footprint_json)
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=422, detail="Footprint must be valid JSON") from exc
    try:
        return OperationalMediaMetadata.model_validate(
            {
                "caption": caption.strip() if caption else None,
                "captured_at": captured_at,
                "source_label": source_label.strip() if source_label else None,
                "source_class": source_class or "imported",
                "role": role or "single",
                "collection_id": collection_id.strip() if collection_id else None,
                "latitude": latitude,
                "longitude": longitude,
                "footprint": footprint,
            }
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


__all__ = [
    "MediaRole",
    "MediaSourceClass",
    "OperationalMediaMetadata",
    "parse_operational_media_metadata",
]
