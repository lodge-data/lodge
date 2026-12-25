"""Value objects shared by geographic time-series readers."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from backend.modules.ontology.timeseries.service import Granularity

TrackStatus = Literal["ok", "over_budget", "no_binding", "no_observations"]


@dataclass(frozen=True)
class TrackPoint:
    """One discrete observation: a position reported at one instant."""

    timestamp: datetime
    lon: float
    lat: float


@dataclass(frozen=True)
class TrackValidityPoint:
    """One coordinate that is effective over a declared valid-time interval."""

    valid_from: datetime
    valid_to: datetime | None
    observed_at: datetime
    lon: float
    lat: float
    latitude_observation_id: uuid.UUID
    longitude_observation_id: uuid.UUID
    latitude_evidence: str
    longitude_evidence: str
    source_locator: dict[str, Any] | None


@dataclass(frozen=True)
class TrackPath:
    """Drawable geometry with a stated provenance."""

    provenance: str
    start: datetime
    end: datetime
    coordinates: list[tuple[float, float]]


@dataclass(frozen=True)
class TrackSegment:
    """One source's coordinate observations for one entity."""

    datatable_id: uuid.UUID | None
    identity_filter_key: str
    points: list[TrackPoint]
    paths: list[TrackPath]
    out_of_range_points: int
    validity_points: list[TrackValidityPoint] = field(default_factory=list)
    source_kind: Literal["datatable", "native"] = "datatable"
    source_id: str = ""
    unpaired_points: int = 0


@dataclass(frozen=True)
class EntityTrack:
    """One entity's geographic time series over the requested window."""

    entity_id: uuid.UUID
    entity_type: str
    status: TrackStatus
    granularity: Granularity
    start: datetime
    end: datetime
    point_count: int
    point_budget: int
    suggested_granularity: Granularity | None
    segments: list[TrackSegment]


__all__ = [
    "EntityTrack",
    "TrackPath",
    "TrackPoint",
    "TrackSegment",
    "TrackStatus",
    "TrackValidityPoint",
]
