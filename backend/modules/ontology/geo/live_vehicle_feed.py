"""Ingest public or simulated vehicle observations as replayable ontology tracks.

The mechanics -- datatable, upsert, mapping, conditional materialization --
now live in ``observations.positional`` and are shared with every other
positional feed. What remains here is what actually makes this feed a vehicle
feed: its entity type and map binding, the fact that a transit source hands you
a stable ``vehicle_id`` so identity arrives with the observation, and the
reported-status transitions that a camera has no equivalent of.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterable

import pandas as pd
from sqlmodel import Session

from backend.models.knowledge.entity_type_definitions import STRATUM_OPERATIONAL
from backend.models.projects.projects import Project
from backend.modules.ontology.observations.positional import (
    PositionalFeed,
    ingest_positional_observations,
    utc,
)

# Re-exported so callers that patch or import materialization through this
# module keep working after the mechanics moved.
from backend.modules.ontology.tabular_mapping.service import (  # noqa: F401
    materialize_tabular_ontology_mapping,
)

LIVE_VEHICLE_TYPE = "live_vehicle"
LIVE_VEHICLE_TABLE = "Live vehicle observations"
LIVE_VEHICLE_SOURCE = "operational-map:live-vehicles"
LIVE_VEHICLE_FIX_KEY = ["source", "vehicle_id", "observed_at"]
MAX_VEHICLES_PER_POLL = 50
LIVE_VEHICLE_OPERATIONAL_CONFIG: dict[str, Any] = {
    "enabled": True,
    "initial_state": "in_transit",
    "states": [
        {"name": "dispatched", "display_name": "Dispatched", "color": "#f59e0b"},
        {"name": "in_transit", "display_name": "In transit", "color": "#2563eb"},
        {"name": "incoming", "display_name": "Incoming", "color": "#f59e0b"},
        {"name": "stopped", "display_name": "Stopped", "color": "#8b5cf6"},
        {"name": "unavailable", "display_name": "Unavailable", "color": "#64748b"},
    ],
}

LIVE_VEHICLE_FEED = PositionalFeed(
    entity_type=LIVE_VEHICLE_TYPE,
    entity_display_name="Live vehicle",
    entity_description=("A vehicle position reported by a live external or simulated feed."),
    table_display_name=LIVE_VEHICLE_TABLE,
    source=LIVE_VEHICLE_SOURCE,
    physical_name_hint="live_vehicle_observations",
    fix_key=tuple(LIVE_VEHICLE_FIX_KEY),
    # A transit feed supplies identity. That is the one thing a camera cannot
    # do, and the reason this feed is simpler than the edge sensor one.
    identity_column="vehicle_id",
    name_column="vehicle_id",
    time_series=(
        {
            "property": "latitude",
            "timestamp_column": "observed_at",
            "value_column": "latitude",
            "value_type": "number",
        },
        {
            "property": "longitude",
            "timestamp_column": "observed_at",
            "value_column": "longitude",
            "value_type": "number",
        },
    ),
    properties=(
        {"name": "latitude", "type": "number"},
        {"name": "longitude", "type": "number"},
    ),
    mapping_title="Live vehicle track mapping",
    icon="bus",
    color="#0ea5e9",
    stratum=STRATUM_OPERATIONAL,
    operational_config=LIVE_VEHICLE_OPERATIONAL_CONFIG,
    geo_track_binding={
        "kind": "lat_lon_series",
        "lat_property": "latitude",
        "lon_property": "longitude",
        "srid": 4326,
    },
    projection_trigger_kind="live_vehicle_feed",
    observation_bindings={
        "state": {
            "value_column": "status",
            "observed_at_column": "observed_at",
            "value_to_state": {
                "dispatched": "dispatched",
                "in_transit_to": "in_transit",
                "in_transit": "in_transit",
                "incoming_at": "incoming",
                "incoming": "incoming",
                "stopped_at": "stopped",
                "stopped": "stopped",
            },
            "default_state": "unavailable",
            "context_columns": ["source", "route_id"],
        }
    },
)


@dataclass(frozen=True)
class VehicleObservation:
    """One source-reported fix for one stable vehicle identity."""

    vehicle_id: str
    observed_at: datetime
    latitude: float
    longitude: float
    source: str
    label: str | None = None
    route_id: str | None = None
    bearing: float | None = None
    status: str | None = None


@dataclass(frozen=True)
class LiveVehicleBatchResult:
    datatable_id: uuid.UUID
    mapping_id: uuid.UUID
    observation_count: int
    entity_count: int


def ingest_live_vehicle_observations(
    session: Session,
    *,
    project_id: uuid.UUID,
    observations: Iterable[VehicleObservation],
    actor_id: uuid.UUID | None = None,
) -> LiveVehicleBatchResult:
    """Persist one fix batch, materialize stable entities, and invalidate live maps."""

    project = session.get(Project, project_id)
    if project is None:
        raise ValueError(f"project {project_id} not found")
    batch = _validated_batch(observations)
    if not batch:
        raise ValueError("a live vehicle batch must contain at least one observation")

    result = ingest_positional_observations(
        session,
        project_id=project.id,
        feed=LIVE_VEHICLE_FEED,
        frame=_observations_frame(batch),
        actor_id=actor_id,
    )
    session.commit()
    return LiveVehicleBatchResult(
        datatable_id=result.datatable_id,
        mapping_id=result.mapping_id,
        observation_count=result.observation_count,
        entity_count=result.identity_count,
    )


def _validated_batch(
    observations: Iterable[VehicleObservation],
) -> list[VehicleObservation]:
    rows = list(observations)
    if len(rows) > MAX_VEHICLES_PER_POLL:
        raise ValueError(f"one poll may contain at most {MAX_VEHICLES_PER_POLL} observations")
    seen: set[tuple[str, datetime]] = set()
    clean: list[VehicleObservation] = []
    for row in rows:
        if not row.vehicle_id.strip():
            raise ValueError("vehicle_id must not be blank")
        if not (-90 <= row.latitude <= 90 and -180 <= row.longitude <= 180):
            raise ValueError(f"invalid coordinates for {row.vehicle_id}")
        normalized = VehicleObservation(
            **{
                **row.__dict__,
                "vehicle_id": row.vehicle_id.strip(),
                "observed_at": utc(row.observed_at),
                # Source spelling/casing is an adapter concern. The ontology
                # binding receives one normalized vocabulary and only decides
                # how those values map onto declared lifecycle states.
                "status": (row.status or "").strip().lower() or None,
            }
        )
        key = (normalized.vehicle_id, normalized.observed_at)
        if key not in seen:
            seen.add(key)
            clean.append(normalized)
    return clean


def _observations_frame(rows: list[VehicleObservation]) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "vehicle_id": row.vehicle_id,
                # Keep the wire representation stable across source adapters and
                # table generations. Track reads normalize the ISO value to UTC.
                "observed_at": row.observed_at.isoformat(),
                "latitude": row.latitude,
                "longitude": row.longitude,
                "source": row.source,
                "label": row.label,
                "route_id": row.route_id,
                "bearing": row.bearing,
                "status": row.status,
            }
            for row in rows
        ]
    )


__all__ = [
    "VehicleObservation",
    "LiveVehicleBatchResult",
    "ingest_live_vehicle_observations",
    "LIVE_VEHICLE_TYPE",
    "LIVE_VEHICLE_FEED",
]
