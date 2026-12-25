import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

from backend.api.network.geo_track_payloads import planned_segment_payload


def _fixture(*, status: str = "succeeded"):
    entity_id = uuid.uuid4()
    project_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    run_id = uuid.uuid4()
    authoritative = {
        "resource": {"id": str(entity_id), "name": "Truck 18"},
        "geometry": {
            "type": "LineString",
            "coordinates": [[-87.94, 42.90], [-87.92, 43.01]],
        },
        "stops": [],
        "scheduled_start_at": "2026-08-14T12:00:00+00:00",
        "scheduled_end_at": "2026-08-14T13:00:00+00:00",
        "distance_meters": 12_000.0,
        "duration_seconds": 3_600.0,
        "road_backed": True,
    }
    planned_route = {
        **authoritative,
        "operation_run_id": str(run_id),
        "provider": "osrm",
    }
    entity = SimpleNamespace(
        id=entity_id,
        project_id=project_id,
        tenant_id=tenant_id,
        project_branch_id=None,
        properties={"planned_route": planned_route},
    )
    run = SimpleNamespace(
        id=run_id,
        status=status,
        project_id=project_id,
        tenant_id=tenant_id,
        project_branch_id=None,
        result={
            "route_planning": {
                "provider": "osrm",
                "routes": [authoritative],
            }
        },
    )
    session = Mock()
    session.get.return_value = run
    return session, entity


def test_planned_segment_requires_matching_successful_operation_result() -> None:
    session, entity = _fixture()

    segment = planned_segment_payload(
        session,
        entity,
        start=datetime(2026, 8, 14, 11, tzinfo=timezone.utc),
        end=datetime(2026, 8, 14, 14, tzinfo=timezone.utc),
    )

    assert segment is not None
    assert segment["provider"] == "osrm"
    assert segment["plan_id"] == entity.properties["planned_route"]["operation_run_id"]


def test_planned_segment_rejects_geometry_modified_after_operation() -> None:
    session, entity = _fixture()
    entity.properties["planned_route"]["geometry"] = {
        "type": "LineString",
        "coordinates": [[-87.94, 42.90], [-89.40, 43.07]],
    }

    assert (
        planned_segment_payload(
            session,
            entity,
            start=datetime(2026, 8, 14, 11, tzinfo=timezone.utc),
            end=datetime(2026, 8, 14, 14, tzinfo=timezone.utc),
        )
        is None
    )


def test_planned_segment_rejects_failed_operation() -> None:
    session, entity = _fixture(status="failed")

    assert (
        planned_segment_payload(
            session,
            entity,
            start=datetime(2026, 8, 14, 11, tzinfo=timezone.utc),
            end=datetime(2026, 8, 14, 14, tzinfo=timezone.utc),
        )
        is None
    )
