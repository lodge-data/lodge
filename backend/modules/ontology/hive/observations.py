"""Edge sensor observations as a positional feed.

A camera, an mmWave sensor, or a microcontroller reports what it sees and
deliberately does not claim to know what it *is*. Identity is decided centrally,
because identity decided at each edge is not identity: ten observers with
private id spaces produce ten private worlds that cannot be coordinated
against.

So this is a feed spec, not a pipeline. Everything mechanical lives in
``observations.positional``, shared with the vehicle feed. The only thing that
makes this feed different is that ``entity_key`` is resolved upstream rather
than supplied by the source.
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
from backend.modules.ontology.hive.belief_recovery import recover_prior_beliefs
from backend.modules.ontology.hive.resolver import Belief
from backend.modules.ontology.observations.positional import (
    PositionalBatchResult,
    PositionalFeed,
    ingest_positional_observations,
    utc,
)

HIVE_OBJECT_TYPE = "hive_object"
HIVE_SOURCE = "hive:edge-observers"

HIVE_FEED = PositionalFeed(
    entity_type=HIVE_OBJECT_TYPE,
    entity_display_name="Observed object",
    entity_description=(
        "A physical object believed to exist because one or more edge sensors "
        "reported it. Position is a time series, so the object persists between "
        "observations rather than existing only while something is looking at it."
    ),
    table_display_name="Hive sensor observations",
    source=HIVE_SOURCE,
    physical_name_hint="hive_observations",
    # Source identity, not the resolver's conclusion. Two local tracklets may
    # resolve to one entity without either source claim disappearing.
    fix_key=("observer", "local_id", "observed_at"),
    identity_column="entity_key",
    name_column="label",
    time_series=(
        {
            "property": "x",
            "timestamp_column": "observed_at",
            "value_column": "x",
            "value_type": "number",
        },
        {
            "property": "y",
            "timestamp_column": "observed_at",
            "value_column": "y",
            "value_type": "number",
        },
        {
            "property": "confidence",
            "timestamp_column": "observed_at",
            "value_column": "confidence",
            "value_type": "number",
        },
        # Normalized position travels between devices; raw pixels do not. A
        # 1080p camera and a 720p one describing the same spot in the room
        # disagree in pixels and agree here.
        {
            "property": "nx",
            "timestamp_column": "observed_at",
            "value_column": "nx",
            "value_type": "number",
        },
        {
            "property": "ny",
            "timestamp_column": "observed_at",
            "value_column": "ny",
            "value_type": "number",
        },
        # Scene brightness at the moment of the detection. A low-confidence
        # detection in a dark room and a low-confidence detection in a lit one
        # mean different things, and only this distinguishes them.
        {
            "property": "brightness",
            "timestamp_column": "observed_at",
            "value_column": "brightness",
            "value_type": "number",
        },
    ),
    properties=(
        {"name": "x", "type": "number"},
        {"name": "y", "type": "number"},
        {"name": "object_class", "type": "string"},
        {"name": "observer", "type": "string"},
        {"name": "local_id", "type": "string"},
        {"name": "confidence", "type": "number"},
        # Where the sensor was standing. The single most discriminating field
        # a camera can report: two same-class objects seen in different places
        # are different objects, and without this the resolver has no way to
        # know the laptop moved rooms between sessions.
        {"name": "place", "type": "string"},
        {"name": "latitude", "type": "number"},
        {"name": "longitude", "type": "number"},
        # What did the observing, and with what. Needed to compare evidence
        # from a phone camera against evidence from a fixed webcam.
        {"name": "device", "type": "string"},
        {"name": "detector", "type": "string"},
        {"name": "frame_width", "type": "number"},
        {"name": "frame_height", "type": "number"},
        # Frame-relative geometry, so a detection is comparable across
        # resolutions and aspect ratios.
        {"name": "nx", "type": "number"},
        {"name": "ny", "type": "number"},
        {"name": "nw", "type": "number"},
        {"name": "nh", "type": "number"},
        {"name": "brightness", "type": "number"},
        # How long the edge tracker has held this tracklet. A one-frame
        # detection is far weaker evidence than one held for two hundred.
        {"name": "track_age_frames", "type": "number"},
        # True when the box touches the frame border, meaning the object is
        # partly outside the view. Explains a shrunken extent or a poor crop
        # that would otherwise read as the object changing.
        {"name": "edge_contact", "type": "string"},
    ),
    # Without these an object arrives in the ontology as a bare name with
    # nothing attached: no class, no reporting sensor, nothing a person or a
    # judge can reason about.
    property_mappings=(
        {"column": "object_class", "property": "object_class"},
        {"column": "observer", "property": "observer"},
        {"column": "local_id", "property": "local_id"},
        {"column": "place", "property": "place"},
        {"column": "device", "property": "device"},
        {"column": "detector", "property": "detector"},
        {"column": "frame_width", "property": "frame_width"},
        {"column": "frame_height", "property": "frame_height"},
        {"column": "latitude", "property": "latitude"},
        {"column": "longitude", "property": "longitude"},
    ),
    mapping_title="Hive observation mapping",
    icon="box",
    color="#22c55e",
    stratum=STRATUM_OPERATIONAL,
    projection_trigger_kind="hive_edge_feed",
    evidence_columns=(
        # The identity claim is only auditable when the source row retains why
        # this observation was assigned to this entity.
        {"name": "resolution_reason", "type": "string"},
        {"name": "resolution_is_new", "type": "boolean"},
        {"name": "source_message_id", "type": "string"},
        {"name": "extent_px", "type": "number"},
        {"name": "spatial_frame_entity_id", "type": "string"},
        {"name": "local_x_m", "type": "number"},
        {"name": "local_y_m", "type": "number"},
        {"name": "local_z_m", "type": "number"},
        {"name": "width_m", "type": "number"},
        {"name": "depth_m", "type": "number"},
        {"name": "height_m", "type": "number"},
    ),
    observation_bindings={
        "spatial": {
            "frame_entity_id_column": "spatial_frame_entity_id",
            "x_m_column": "local_x_m",
            "y_m_column": "local_y_m",
            "z_m_column": "local_z_m",
            "observed_at_column": "observed_at",
            "confidence_column": "confidence",
            "width_m_column": "width_m",
            "depth_m_column": "depth_m",
            "height_m_column": "height_m",
        }
    },
)


@dataclass(frozen=True)
class HiveObservation:
    """One edge report, with identity already resolved by the caller."""

    entity_key: str
    observer: str
    observed_at: datetime
    object_class: str
    x: float
    y: float
    confidence: float
    local_id: str
    resolution_reason: str
    resolution_is_new: bool
    extent_px: float
    source_message_id: uuid.UUID | None = None
    label: str | None = None
    # Evidence, not decoration. An appearance judge comparing two observations
    # needs pixels; without this the crop the observer already captured is
    # parsed and then dropped, and resolution has nothing to look at.
    #
    # Carried on the observation, never written as a table column: the bytes
    # are stored once as a file asset, and a base64 copy per row would duplicate
    # every image inside the DataTable.
    crop_jpeg_b64: str | None = None

    # --- sensor context -------------------------------------------------
    # Everything the observer can cheaply report about the circumstances of
    # the sighting. Kept by default rather than filtered at the edge: a field
    # nobody uses today costs one column, while a field discarded at capture
    # time is gone for good, and this is the evidence resolution reasons over.
    place: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    device: str | None = None
    detector: str | None = None
    frame_width: int | None = None
    frame_height: int | None = None
    nx: float | None = None
    ny: float | None = None
    nw: float | None = None
    nh: float | None = None
    brightness: float | None = None
    track_age_frames: int | None = None
    edge_contact: bool = False
    # Calibrated local metric coordinates. Pixel and normalized frame
    # coordinates remain evidence in the source table; only this explicit
    # coordinate-frame contract may project an object into a room model.
    spatial_frame_entity_id: uuid.UUID | None = None
    local_x_m: float | None = None
    local_y_m: float | None = None
    local_z_m: float | None = None
    width_m: float | None = None
    depth_m: float | None = None
    height_m: float | None = None


def ingest_hive_observations(
    session: Session,
    *,
    project_id: uuid.UUID,
    observations: Iterable[HiveObservation],
    actor_id: uuid.UUID | None = None,
) -> PositionalBatchResult:
    batch = _validated(observations)
    if not batch:
        raise ValueError("a hive batch must contain at least one observation")
    return ingest_positional_observations(
        session,
        project_id=project_id,
        feed=HIVE_FEED,
        frame=_frame(batch),
        actor_id=actor_id,
    )


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _maybe_float(value: float | None) -> float | None:
    return None if value is None else float(value)


def _maybe_int(value: int | None) -> int | None:
    return None if value is None else int(value)


def _validated(observations: Iterable[HiveObservation]) -> list[HiveObservation]:
    seen: set[tuple[str, str, datetime]] = set()
    clean: list[HiveObservation] = []
    for row in observations:
        if not row.entity_key.strip():
            raise ValueError("every observation needs a resolved entity_key")
        if not row.observer.strip():
            raise ValueError("every observation needs an observer")
        if not row.local_id or not row.local_id.strip():
            raise ValueError("every observation needs a source local_id")
        if not row.resolution_reason.strip() or not isinstance(row.resolution_is_new, bool):
            raise ValueError("every observation needs a resolver decision and boolean outcome")
        normalized = HiveObservation(
            entity_key=row.entity_key.strip(),
            observer=row.observer.strip(),
            observed_at=utc(row.observed_at),
            object_class=row.object_class,
            x=float(row.x),
            y=float(row.y),
            confidence=float(row.confidence),
            local_id=row.local_id.strip(),
            label=row.label,
            crop_jpeg_b64=row.crop_jpeg_b64,
            resolution_reason=row.resolution_reason.strip(),
            resolution_is_new=row.resolution_is_new,
            extent_px=float(row.extent_px),
            source_message_id=row.source_message_id,
            place=_clean(row.place),
            latitude=_maybe_float(row.latitude),
            longitude=_maybe_float(row.longitude),
            device=_clean(row.device),
            detector=_clean(row.detector),
            frame_width=_maybe_int(row.frame_width),
            frame_height=_maybe_int(row.frame_height),
            nx=_maybe_float(row.nx),
            ny=_maybe_float(row.ny),
            nw=_maybe_float(row.nw),
            nh=_maybe_float(row.nh),
            brightness=_maybe_float(row.brightness),
            track_age_frames=_maybe_int(row.track_age_frames),
            edge_contact=bool(row.edge_contact),
            spatial_frame_entity_id=row.spatial_frame_entity_id,
            local_x_m=_maybe_float(row.local_x_m),
            local_y_m=_maybe_float(row.local_y_m),
            local_z_m=_maybe_float(row.local_z_m),
            width_m=_maybe_float(row.width_m),
            depth_m=_maybe_float(row.depth_m),
            height_m=_maybe_float(row.height_m),
        )
        spatial_values = (
            normalized.local_x_m,
            normalized.local_y_m,
            normalized.local_z_m,
        )
        if normalized.spatial_frame_entity_id is None and any(
            value is not None for value in spatial_values
        ):
            raise ValueError("local coordinates require a spatial frame entity")
        if normalized.spatial_frame_entity_id is not None and any(
            value is None or not math.isfinite(value) for value in spatial_values
        ):
            raise ValueError("a spatial observation requires three finite local coordinates")
        dimensions = (normalized.width_m, normalized.depth_m, normalized.height_m)
        if not math.isfinite(normalized.extent_px) or normalized.extent_px <= 0:
            raise ValueError("observation extent_px must be finite and positive")
        if any(value is not None for value in dimensions) and not all(
            value is not None and math.isfinite(value) and value > 0 for value in dimensions
        ):
            raise ValueError("metric object dimensions require three finite positive values")
        # Deduplicate on the fix key so one batch cannot contain two rows that
        # would collide on upsert.
        key = (normalized.observer, normalized.local_id or "", normalized.observed_at)
        if key not in seen:
            seen.add(key)
            clean.append(normalized)
    return clean


def _frame(rows: list[HiveObservation]) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "observer": row.observer,
                "entity_key": row.entity_key,
                "observed_at": row.observed_at.isoformat(),
                "object_class": row.object_class,
                "x": row.x,
                "y": row.y,
                "confidence": row.confidence,
                "local_id": row.local_id,
                "label": row.label or row.object_class,
                # Empty string rather than None for text columns: the table is
                # written by COPY, and a missing key is a schema mismatch while
                # an empty cell is simply "the sensor did not say".
                "place": row.place or "",
                "device": row.device or "",
                "detector": row.detector or "",
                "latitude": row.latitude,
                "longitude": row.longitude,
                "frame_width": row.frame_width,
                "frame_height": row.frame_height,
                "nx": row.nx,
                "ny": row.ny,
                "nw": row.nw,
                "nh": row.nh,
                "brightness": row.brightness,
                "track_age_frames": row.track_age_frames,
                "edge_contact": "true" if row.edge_contact else "false",
                "resolution_reason": row.resolution_reason,
                "resolution_is_new": row.resolution_is_new,
                "source_message_id": str(row.source_message_id or ""),
                "extent_px": row.extent_px,
                # Retain the calibrated source claim as observation evidence.
                # It is deliberately absent from HIVE_FEED.properties: the
                # governed placement projector owns room pose, not Entity.properties.
                "spatial_frame_entity_id": str(row.spatial_frame_entity_id or ""),
                "local_x_m": row.local_x_m,
                "local_y_m": row.local_y_m,
                "local_z_m": row.local_z_m,
                "width_m": row.width_m,
                "depth_m": row.depth_m,
                "height_m": row.height_m,
            }
            for row in rows
        ]
    )


def prior_beliefs(session: Session, *, project_id: uuid.UUID) -> list[Belief]:
    """Last known state per object, read back from what was already ingested.

    This is what lets a restarted bridge continue believing in objects it
    established earlier instead of duplicating them.
    """

    return recover_prior_beliefs(session, project_id=project_id, source_path=HIVE_SOURCE)


__all__ = [
    "HiveObservation",
    "ingest_hive_observations",
    "prior_beliefs",
    "HIVE_OBJECT_TYPE",
    "HIVE_FEED",
]
