"""The sensors themselves, as entities.

An observer was a string in a column. That answers "which camera reported
this" and nothing else: not where the camera is, not when it was last heard
from, not whether the room went dark an hour ago. A fleet you cannot query is
a fleet you cannot operate.

So a sensor is an entity like anything else, built through the same positional
machinery as the objects it observes. It has a position (where it stands), a
state over time (how bright the scene is, how much it is seeing), and an
identity that survives restarts. That it happens to be the thing doing the
observing is not a reason for it to live outside the ontology.

Heartbeats, not observations: one row per authenticated device report, carrying
what the sensor knew about itself at that moment. A camera that sees nothing still
reports, because "the kitchen camera has been up for six hours and detected
nothing" is a fact about the world, and a feed that only speaks when it has
detections cannot express it.
"""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Iterable

import pandas as pd
from sqlmodel import Session

from backend.models.knowledge.entity_type_definitions import STRATUM_OPERATIONAL
from backend.modules.ontology.observations.positional import (
    PositionalBatchResult,
    PositionalFeed,
    ingest_positional_observations,
    utc,
)

SENSOR_TYPE = "hive_sensor"
SENSOR_SOURCE = "hive:edge-sensors"

SENSOR_FEED = PositionalFeed(
    entity_type=SENSOR_TYPE,
    entity_display_name="Edge sensor",
    entity_description=(
        "A device that reports what it observes. Its own position, health and "
        "field of view are a time series, so a camera that was moved, went "
        "dark, or stopped reporting is answerable after the fact rather than "
        "being invisible until someone notices the objects went stale."
    ),
    table_display_name="Hive edge sensors",
    source=SENSOR_SOURCE,
    physical_name_hint="hive_sensors",
    # One heartbeat per device per instant. The device is the identity.
    fix_key=("observer", "reported_at"),
    identity_column="observer",
    name_column="observer",
    time_series=(
        {
            "property": "latitude",
            "timestamp_column": "reported_at",
            "value_column": "latitude",
            "value_type": "number",
        },
        {
            "property": "longitude",
            "timestamp_column": "reported_at",
            "value_column": "longitude",
            "value_type": "number",
        },
        # What the room looked like, and how much was in it. Together these
        # separate "the camera is broken" from "the room is empty and dark".
        {
            "property": "brightness",
            "timestamp_column": "reported_at",
            "value_column": "brightness",
            "value_type": "number",
        },
        {
            "property": "tracked_objects",
            "timestamp_column": "reported_at",
            "value_column": "tracked_objects",
            "value_type": "number",
        },
        {
            "property": "outbox_pending",
            "timestamp_column": "reported_at",
            "value_column": "outbox_pending",
            "value_type": "number",
        },
        {
            "property": "outbox_oldest_age_seconds",
            "timestamp_column": "reported_at",
            "value_column": "outbox_oldest_age_seconds",
            "value_type": "number",
        },
        {
            "property": "broker_connected",
            "timestamp_column": "reported_at",
            "value_column": "broker_connected",
            "value_type": "boolean",
        },
    ),
    properties=(
        {"name": "observer", "type": "string"},
        {"name": "place", "type": "string"},
        {"name": "device", "type": "string"},
        {"name": "detector", "type": "string"},
        {"name": "latitude", "type": "number"},
        {"name": "longitude", "type": "number"},
        {"name": "frame_width", "type": "number"},
        {"name": "frame_height", "type": "number"},
        {"name": "brightness", "type": "number"},
        {"name": "tracked_objects", "type": "number"},
        {"name": "outbox_pending", "type": "number"},
        {"name": "outbox_oldest_age_seconds", "type": "number"},
        {"name": "broker_connected", "type": "boolean"},
    ),
    property_mappings=(
        {"column": "place", "property": "place"},
        {"column": "device", "property": "device"},
        {"column": "detector", "property": "detector"},
        {"column": "frame_width", "property": "frame_width"},
        {"column": "frame_height", "property": "frame_height"},
    ),
    mapping_title="Hive sensor mapping",
    icon="camera",
    color="#38bdf8",
    stratum=STRATUM_OPERATIONAL,
    # A sensor with coordinates belongs on the map. Objects inherit the
    # camera's position rather than their own, so the sensor is the honest
    # thing to place there.
    geo_track_binding={
        "kind": "lat_lon_series",
        "lat_property": "latitude",
        "lon_property": "longitude",
        "srid": 4326,
    },
    projection_trigger_kind="hive_sensor_feed",
    evidence_columns=(
        {"name": "spatial_frame_entity_id", "type": "string"},
        {"name": "local_x_m", "type": "number"},
        {"name": "local_y_m", "type": "number"},
        {"name": "local_z_m", "type": "number"},
        {"name": "source_message_id", "type": "string"},
    ),
    observation_bindings={
        "spatial": {
            "frame_entity_id_column": "spatial_frame_entity_id",
            "x_m_column": "local_x_m",
            "y_m_column": "local_y_m",
            "z_m_column": "local_z_m",
            "observed_at_column": "reported_at",
        }
    },
)


@dataclass(frozen=True)
class SensorHeartbeat:
    """What one device knew about itself at one instant."""

    observer: str
    reported_at: datetime
    place: str | None = None
    device: str | None = None
    detector: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    frame_width: int | None = None
    frame_height: int | None = None
    brightness: float | None = None
    tracked_objects: int = 0
    outbox_pending: int | None = None
    outbox_oldest_age_seconds: float | None = None
    broker_connected: bool | None = None
    spatial_frame_entity_id: uuid.UUID | None = None
    local_x_m: float | None = None
    local_y_m: float | None = None
    local_z_m: float | None = None
    source_message_id: uuid.UUID | None = None


def ingest_sensor_heartbeats(
    session: Session,
    *,
    project_id: uuid.UUID,
    heartbeats: Iterable[SensorHeartbeat],
    actor_id: uuid.UUID | None = None,
) -> PositionalBatchResult:
    """Record what each device reported about itself."""

    batch = _validated(heartbeats)
    if not batch:
        raise ValueError("a sensor batch must contain at least one heartbeat")
    return ingest_positional_observations(
        session,
        project_id=project_id,
        feed=SENSOR_FEED,
        frame=_frame(batch),
        actor_id=actor_id,
    )


def _validated(heartbeats: Iterable[SensorHeartbeat]) -> list[SensorHeartbeat]:
    seen: set[tuple[str, datetime]] = set()
    clean: list[SensorHeartbeat] = []
    for row in heartbeats:
        observer = row.observer.strip()
        if not observer:
            raise ValueError("every heartbeat needs an observer")
        if row.outbox_pending is not None and (
            isinstance(row.outbox_pending, bool)
            or not isinstance(row.outbox_pending, int)
            or row.outbox_pending < 0
            or row.outbox_pending > 2_147_483_647
        ):
            raise ValueError("outbox pending count must be a non-negative 32-bit integer")
        if isinstance(row.outbox_oldest_age_seconds, bool):
            raise ValueError("outbox age must be numeric")
        normalized = SensorHeartbeat(
            observer=observer,
            reported_at=utc(row.reported_at),
            place=(row.place or "").strip() or None,
            device=(row.device or "").strip() or None,
            detector=(row.detector or "").strip() or None,
            latitude=None if row.latitude is None else float(row.latitude),
            longitude=None if row.longitude is None else float(row.longitude),
            frame_width=None if row.frame_width is None else int(row.frame_width),
            frame_height=None if row.frame_height is None else int(row.frame_height),
            brightness=None if row.brightness is None else float(row.brightness),
            tracked_objects=int(row.tracked_objects),
            outbox_pending=None if row.outbox_pending is None else int(row.outbox_pending),
            outbox_oldest_age_seconds=(
                None
                if row.outbox_oldest_age_seconds is None
                else float(row.outbox_oldest_age_seconds)
            ),
            broker_connected=row.broker_connected,
            spatial_frame_entity_id=row.spatial_frame_entity_id,
            local_x_m=None if row.local_x_m is None else float(row.local_x_m),
            local_y_m=None if row.local_y_m is None else float(row.local_y_m),
            local_z_m=None if row.local_z_m is None else float(row.local_z_m),
            source_message_id=row.source_message_id,
        )
        spatial_values = (normalized.local_x_m, normalized.local_y_m, normalized.local_z_m)
        if normalized.spatial_frame_entity_id is None and any(
            value is not None for value in spatial_values
        ):
            raise ValueError("local coordinates require a spatial frame entity")
        if normalized.spatial_frame_entity_id is not None and any(
            value is None or not math.isfinite(value) for value in spatial_values
        ):
            raise ValueError("a sensor spatial pose requires three finite local coordinates")
        key = (normalized.observer, normalized.reported_at)
        if normalized.outbox_oldest_age_seconds is not None and (
            normalized.outbox_oldest_age_seconds < 0
            or not math.isfinite(normalized.outbox_oldest_age_seconds)
        ):
            raise ValueError("outbox age must be finite and non-negative")
        if normalized.broker_connected is not None and not isinstance(
            normalized.broker_connected, bool
        ):
            raise ValueError("broker connection state must be boolean")
        if key not in seen:
            seen.add(key)
            clean.append(normalized)
    return clean


def _frame(rows: list[SensorHeartbeat]) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "observer": row.observer,
                "reported_at": row.reported_at.isoformat(),
                "place": row.place or "",
                "device": row.device or "",
                "detector": row.detector or "",
                "latitude": row.latitude,
                "longitude": row.longitude,
                "frame_width": row.frame_width,
                "frame_height": row.frame_height,
                "brightness": row.brightness,
                "tracked_objects": row.tracked_objects,
                "outbox_pending": row.outbox_pending,
                "outbox_oldest_age_seconds": row.outbox_oldest_age_seconds,
                "broker_connected": row.broker_connected,
                # Preserve the source claim without mapping room pose into
                # arbitrary entity properties; the placement projector owns it.
                "spatial_frame_entity_id": str(row.spatial_frame_entity_id or ""),
                "local_x_m": row.local_x_m,
                "local_y_m": row.local_y_m,
                "local_z_m": row.local_z_m,
                "source_message_id": str(row.source_message_id or ""),
            }
            for row in rows
        ]
    )


__all__ = [
    "SENSOR_FEED",
    "SENSOR_SOURCE",
    "SENSOR_TYPE",
    "SensorHeartbeat",
    "ingest_sensor_heartbeats",
]
