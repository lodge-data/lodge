from __future__ import annotations

from datetime import datetime, timezone

import httpx
import pytest

from backend.modules.ontology.geo.live_vehicle_feed import (
    LIVE_VEHICLE_FEED,
    VehicleObservation,
    _validated_batch,
)
from backend.scripts.integrations.live_vehicle_sources import (
    fetch_mbta_vehicle_observations,
    simulated_vehicle_observations,
)

pytestmark = pytest.mark.unit


def test_adapter_normalizes_status_and_mapping_owns_lifecycle_meaning() -> None:
    observed_at = datetime(2026, 8, 12, 2, 0, tzinfo=timezone.utc)
    normalized = _validated_batch(
        [
            VehicleObservation(
                vehicle_id="v-1",
                observed_at=observed_at,
                latitude=42.35,
                longitude=-71.06,
                source="test",
                status=" IN_TRANSIT_TO ",
            )
        ]
    )
    state_binding = LIVE_VEHICLE_FEED.observation_bindings["state"]
    assert normalized[0].status == "in_transit_to"
    assert state_binding["value_to_state"][normalized[0].status] == "in_transit"
    assert state_binding["default_state"] == "unavailable"


def test_mbta_parser_keeps_stable_identity_and_source_timestamp() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["page[limit]"] == "2"
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "id": "v-1",
                        "attributes": {
                            "latitude": 42.35,
                            "longitude": -71.06,
                            "updated_at": "2026-08-11T22:00:00-04:00",
                            "bearing": 90,
                            "current_status": "IN_TRANSIT_TO",
                            "label": "1887",
                        },
                        "relationships": {"route": {"data": {"id": "Red"}}},
                    }
                ]
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        rows = fetch_mbta_vehicle_observations(limit=2, client=client)

    assert rows == [
        VehicleObservation(
            vehicle_id="MBTA-v-1",
            observed_at=datetime(2026, 8, 12, 2, 0, tzinfo=timezone.utc),
            latitude=42.35,
            longitude=-71.06,
            source="mbta",
            label="1887",
            route_id="Red",
            bearing=90.0,
            status="IN_TRANSIT_TO",
        )
    ]


def test_mbta_parser_rejects_a_snapshot_without_usable_positions() -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"data": []}))
    with httpx.Client(transport=transport) as client:
        with pytest.raises(ValueError, match="no usable vehicle positions"):
            fetch_mbta_vehicle_observations(client=client)


def test_simulator_is_deterministic_and_moves_every_vehicle() -> None:
    now = datetime(2026, 8, 11, 22, 0, tzinfo=timezone.utc)
    first = simulated_vehicle_observations(step=0, observed_at=now)
    repeat = simulated_vehicle_observations(step=0, observed_at=now)
    moved = simulated_vehicle_observations(step=1, observed_at=now)

    assert first == repeat
    assert {row.vehicle_id for row in first} == {row.vehicle_id for row in moved}
    assert all(
        (before.latitude, before.longitude) != (after.latitude, after.longitude)
        for before, after in zip(first, moved, strict=True)
    )


def test_simulator_is_explicitly_demo_data_on_chicago_road_corridors() -> None:
    now = datetime(2026, 8, 11, 22, 0, tzinfo=timezone.utc)
    snapshots = [
        simulated_vehicle_observations(step=step, observed_at=now)
        for step in range(32)
    ]

    assert {row.vehicle_id for row in snapshots[0]} == {
        "DEMO-CHI-1",
        "DEMO-CHI-2",
        "DEMO-CHI-3",
    }
    assert all(
        row.source == "simulator" and row.label.startswith("Simulated ")
        for snapshot in snapshots
        for row in snapshot
    )
    assert all(snapshot[0].longitude == pytest.approx(-87.6244) for snapshot in snapshots)
    assert all(snapshot[1].latitude == pytest.approx(41.8674) for snapshot in snapshots)
    assert all(snapshot[2].longitude == pytest.approx(-87.6866) for snapshot in snapshots)
