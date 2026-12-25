"""Demo source adapters for the normalized live-vehicle ingestion seam."""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any

import httpx

from backend.modules.ontology.geo.live_vehicle_feed import (
    MAX_VEHICLES_PER_POLL,
    VehicleObservation,
)

MBTA_VEHICLES_URL = "https://api-v3.mbta.com/vehicles"

_DEMO_STEPS_PER_LEG = 8
_CHICAGO_DEMO_ROUTES = (
    (
        "DEMO-CHI-1",
        "Simulated Michigan Avenue shuttle",
        "demo-michigan-avenue",
        (
            (41.8684, -87.6244),
            (41.8847, -87.6244),
            (41.9009, -87.6244),
        ),
    ),
    (
        "DEMO-CHI-2",
        "Simulated Roosevelt Road shuttle",
        "demo-roosevelt-road",
        (
            (41.8674, -87.7058),
            (41.8674, -87.6660),
            (41.8674, -87.6262),
        ),
    ),
    (
        "DEMO-CHI-3",
        "Simulated Western Avenue shuttle",
        "demo-western-avenue",
        (
            (41.8520, -87.6866),
            (41.8820, -87.6866),
            (41.9120, -87.6866),
        ),
    ),
)


def fetch_mbta_vehicle_observations(
    *,
    limit: int = 25,
    client: httpx.Client | None = None,
) -> list[VehicleObservation]:
    bounded_limit = min(max(int(limit), 1), MAX_VEHICLES_PER_POLL)
    owns_client = client is None
    http = client or httpx.Client(
        timeout=15.0,
        headers={"User-Agent": "Lodge operational map live-feed demo"},
    )
    try:
        response = http.get(MBTA_VEHICLES_URL, params={"page[limit]": bounded_limit})
        response.raise_for_status()
        payload = response.json()
    finally:
        if owns_client:
            http.close()
    rows = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise ValueError("MBTA response did not contain a data list")
    observations = [parsed for row in rows if (parsed := _parse_mbta_vehicle(row))]
    if not observations:
        raise ValueError("MBTA returned no usable vehicle positions")
    return observations


def simulated_vehicle_observations(
    *,
    step: int,
    observed_at: datetime | None = None,
) -> list[VehicleObservation]:
    """Return deterministic demo vehicles constrained to Chicago road corridors.

    These rows exercise the live ingestion path without claiming to be CTA data.
    Each vehicle travels back and forth along a short named street corridor so
    the resulting breadcrumb remains geographically credible at map scale.
    """
    timestamp = _utc(observed_at or datetime.now(timezone.utc))
    observations: list[VehicleObservation] = []
    for index, (vehicle_id, label, route_id, points) in enumerate(_CHICAGO_DEMO_ROUTES):
        latitude, longitude, bearing = _route_position(points, step + index * 5)
        observations.append(
            VehicleObservation(
                vehicle_id=vehicle_id,
                observed_at=timestamp,
                latitude=latitude,
                longitude=longitude,
                source="simulator",
                label=label,
                route_id=route_id,
                bearing=bearing,
                status="in_transit_to",
            )
        )
    return observations


def _route_position(
    points: tuple[tuple[float, float], ...],
    step: int,
) -> tuple[float, float, float]:
    forward_legs = list(zip(points[:-1], points[1:], strict=True))
    legs = forward_legs + [(end, start) for start, end in reversed(forward_legs)]
    leg_index, step_in_leg = divmod(step, _DEMO_STEPS_PER_LEG)
    start, end = legs[leg_index % len(legs)]
    fraction = step_in_leg / _DEMO_STEPS_PER_LEG
    latitude = start[0] + (end[0] - start[0]) * fraction
    longitude = start[1] + (end[1] - start[1]) * fraction
    east = (end[1] - start[1]) * math.cos(math.radians(latitude))
    north = end[0] - start[0]
    bearing = (math.degrees(math.atan2(east, north)) + 360.0) % 360.0
    return latitude, longitude, bearing


def _parse_mbta_vehicle(row: Any) -> VehicleObservation | None:
    if not isinstance(row, dict) or not isinstance(row.get("id"), str):
        return None
    attributes = row.get("attributes")
    if not isinstance(attributes, dict):
        return None
    try:
        latitude = float(attributes["latitude"])
        longitude = float(attributes["longitude"])
        observed_at = datetime.fromisoformat(str(attributes["updated_at"]).replace("Z", "+00:00"))
    except (KeyError, TypeError, ValueError):
        return None
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        return None
    relationships = row.get("relationships")
    route = relationships.get("route") if isinstance(relationships, dict) else None
    route_data = route.get("data") if isinstance(route, dict) else None
    route_id = route_data.get("id") if isinstance(route_data, dict) else None
    try:
        bearing = float(attributes["bearing"]) if attributes.get("bearing") is not None else None
    except (TypeError, ValueError):
        bearing = None
    return VehicleObservation(
        vehicle_id=f"MBTA-{row['id']}",
        observed_at=_utc(observed_at),
        latitude=latitude,
        longitude=longitude,
        source="mbta",
        label=str(attributes["label"]) if attributes.get("label") else None,
        route_id=str(route_id) if route_id else None,
        bearing=bearing,
        status=str(attributes["current_status"]) if attributes.get("current_status") else None,
    )


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("observation timestamps must include a timezone")
    return value.astimezone(timezone.utc)


__all__ = ["fetch_mbta_vehicle_observations", "simulated_vehicle_observations"]
