"""Governed, lossless replay of explored-space sensor evidence."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.ontology.spatial.coverage_evidence import (
    SpatialCoverageInput,
    SpatialCoverageWrite,
    persist_spatial_coverage_evidence,
)
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.integration.network.test_spatial_placements import _ready_room_model
from backend.tests.support.guest_access import define_dimension, restrict_entity

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _coverage_run(
    session: Session,
    *,
    project: Project,
    target: Entity,
) -> tuple[OntologyOperationRun, Entity]:
    observer = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="depth_sensor",
        canonical_name="Exploration sensor",
    )
    operation_type = OntologyOperationTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"observe_space_{uuid.uuid4().hex[:8]}",
        display_name="Observe space",
        target_entity_type=target.entity_type,
        execution_adapter="resource_task",
    )
    session.add_all([observer, operation_type])
    session.flush()
    run = OntologyOperationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        operation_type_id=operation_type.id,
        target_entity_id=target.id,
        status="succeeded",
    )
    session.add(run)
    session.flush()
    return run, observer


def _record_ray(
    session: Session,
    *,
    project: Project,
    model_id: uuid.UUID,
    run: OntologyOperationRun,
    frame_id: uuid.UUID,
    observer_id: uuid.UUID,
    index: int,
    observed_at: datetime,
) -> SpatialCoverageWrite:
    return persist_spatial_coverage_evidence(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=None,
        site_model_id=model_id,
        source_operation_run_id=run.id,
        evidence=SpatialCoverageInput(
            source_claim_key=f"ray-{index}",
            frame_entity_id=frame_id,
            observer_entity_id=observer_id,
            origin_m=(0.0, 0.0, 0.5),
            endpoint_m=(float(index + 1), 0.0, 0.5),
            terminal_kind="occupied" if index == 1 else "clear",
            observed_at=observed_at,
            confidence=0.9,
            source_locator={"kind": "test_coverage", "ray_index": index},
        ),
    )


def test_coverage_evidence_distinguishes_replay_and_insert_race(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    room, model = _ready_room_model(db_session, project)
    run, observer = _coverage_run(db_session, project=project, target=room)
    observed_at = datetime(2026, 8, 25, 12, 0, tzinfo=timezone.utc)
    first = _record_ray(
        db_session,
        project=project,
        model_id=model.id,
        run=run,
        frame_id=room.id,
        observer_id=observer.id,
        index=0,
        observed_at=observed_at,
    )
    assert first.inserted is True
    db_session.commit()

    with monkeypatch.context() as replay_patch:
        replay_patch.setattr(
            db_session,
            "begin_nested",
            lambda: pytest.fail("an exact replay must not attempt another insert"),
        )
        replay = _record_ray(
            db_session,
            project=project,
            model_id=model.id,
            run=run,
            frame_id=room.id,
            observer_id=observer.id,
            index=0,
            observed_at=observed_at,
        )
    assert replay.evidence.id == first.evidence.id
    assert replay.inserted is False

    original_exec = db_session.exec
    query_count = 0

    class _HiddenFirstResult:
        @staticmethod
        def first() -> None:
            return None

    def hide_first_query(statement, *args, **kwargs):
        nonlocal query_count
        query_count += 1
        if query_count == 1:
            return _HiddenFirstResult()
        return original_exec(statement, *args, **kwargs)

    monkeypatch.setattr(db_session, "exec", hide_first_query)
    race_winner = _record_ray(
        db_session,
        project=project,
        model_id=model.id,
        run=run,
        frame_id=room.id,
        observer_id=observer.id,
        index=0,
        observed_at=observed_at,
    )
    assert race_winner.evidence.id == first.evidence.id
    assert race_winner.inserted is False


def test_coverage_replay_pages_without_inventing_unknown_space(
    db_session: Session,
    project: Project,
    admin_client: TestClient,
) -> None:
    room, model = _ready_room_model(db_session, project)
    run, observer = _coverage_run(db_session, project=project, target=room)
    start = datetime(2026, 8, 25, 12, 0, tzinfo=timezone.utc)
    for index in range(3):
        _record_ray(
            db_session,
            project=project,
            model_id=model.id,
            run=run,
            frame_id=room.id,
            observer_id=observer.id,
            index=index,
            observed_at=start + timedelta(seconds=index),
        )
    db_session.commit()

    first = admin_client.get(
        f"/api/network/site-models/{model.id}/coverage-rays",
        params={
            "observed_after_epoch_seconds": start.timestamp(),
            "observed_before_epoch_seconds": (start + timedelta(seconds=10)).timestamp(),
            "limit": 2,
        },
    )
    assert first.status_code == 200, first.text
    first_payload = first.json()
    assert first_payload["has_more"] is True
    assert first_payload["next_cursor"]
    assert [item["terminal_kind"] for item in first_payload["items"]] == [
        "clear",
        "occupied",
    ]
    assert first_payload["items"][0]["origin_m"] == [0.0, 0.0, 0.5]
    assert first_payload["items"][0]["endpoint_m"] == [1.0, 0.0, 0.5]
    assert first_payload["items"][0]["source_locator"] == {
        "kind": "test_coverage",
        "ray_index": 0,
    }
    assert len(first_payload["items"][0]["claim_fingerprint"]) == 64
    assert len(first_payload["items"][0]["payload_hash"]) == 64

    second = admin_client.get(
        f"/api/network/site-models/{model.id}/coverage-rays",
        params={
            "observed_before_epoch_seconds": (start + timedelta(seconds=10)).timestamp(),
            "cursor": first_payload["next_cursor"],
            "limit": 2,
        },
    )
    assert second.status_code == 200, second.text
    second_payload = second.json()
    assert second_payload["has_more"] is False
    assert second_payload["next_cursor"] is None
    assert [item["endpoint_m"] for item in second_payload["items"]] == [[3.0, 0.0, 0.5]]

    unknown = admin_client.get(
        f"/api/network/site-models/{model.id}/coverage-rays",
        params={
            "observed_after_epoch_seconds": (start + timedelta(seconds=20)).timestamp(),
            "observed_before_epoch_seconds": (start + timedelta(seconds=30)).timestamp(),
        },
    )
    assert unknown.status_code == 200, unknown.text
    assert unknown.json()["items"] == []
    assert unknown.json()["has_more"] is False
    assert unknown.json()["next_cursor"] is None


def test_coverage_replay_rejects_bad_cursor_and_hidden_observer(
    db_session: Session,
    project: Project,
    admin_client: TestClient,
) -> None:
    room, model = _ready_room_model(db_session, project)
    run, observer = _coverage_run(db_session, project=project, target=room)
    observed_at = datetime(2026, 8, 25, 12, 0, tzinfo=timezone.utc)
    _record_ray(
        db_session,
        project=project,
        model_id=model.id,
        run=run,
        frame_id=room.id,
        observer_id=observer.id,
        index=0,
        observed_at=observed_at,
    )
    db_session.commit()

    invalid = admin_client.get(
        f"/api/network/site-models/{model.id}/coverage-rays",
        params={"cursor": "not-a-valid-cursor"},
    )
    assert invalid.status_code == 422
    assert invalid.json()["detail"] == "Coverage cursor is invalid"

    observer.archived_at = observed_at
    db_session.add(observer)
    db_session.commit()
    hidden = admin_client.get(
        f"/api/network/site-models/{model.id}/coverage-rays",
        params={"observed_before_epoch_seconds": (observed_at + timedelta(seconds=1)).timestamp()},
    )
    assert hidden.status_code == 404
    assert hidden.json()["detail"] == "Coverage evidence not found"


def test_coverage_replay_fails_closed_when_the_caller_cannot_read_the_observer(
    db_session: Session,
    project: Project,
    user_client: TestClient,
    normal_user: User,
    admin_user: User,
) -> None:
    room, model = _ready_room_model(db_session, project)
    run, observer = _coverage_run(db_session, project=project, target=room)
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="viewer", tenant_id=None),
            added_by=admin_user.id,
        )
    )
    observed_at = datetime(2026, 8, 25, 12, 0, tzinfo=timezone.utc)
    _record_ray(
        db_session,
        project=project,
        model_id=model.id,
        run=run,
        frame_id=room.id,
        observer_id=observer.id,
        index=0,
        observed_at=observed_at,
    )
    observer_id = observer.id
    db_session.commit()
    defined = define_dimension(db_session, project, "clearance", ["sensors"])
    restrict_entity(db_session, defined, observer_id, "sensors")
    db_session.commit()

    response = user_client.get(
        f"/api/network/site-models/{model.id}/coverage-rays",
        params={"observed_before_epoch_seconds": (observed_at + timedelta(seconds=1)).timestamp()},
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Coverage evidence not found"

    projection = user_client.get(
        f"/api/network/site-models/{model.id}/coverage-projection",
        params={
            "frame_entity_id": str(room.id),
            "observed_before_epoch_seconds": (observed_at + timedelta(seconds=1)).timestamp(),
        },
    )
    assert projection.status_code == 404
    assert projection.json()["detail"] == "Coverage evidence not found"

    empty_denied_observer_window = user_client.get(
        f"/api/network/site-models/{model.id}/coverage-projection",
        params={
            "frame_entity_id": str(room.id),
            "observer_entity_id": str(observer_id),
            "observed_after_epoch_seconds": (observed_at + timedelta(seconds=10)).timestamp(),
            "observed_before_epoch_seconds": (observed_at + timedelta(seconds=20)).timestamp(),
        },
    )
    assert empty_denied_observer_window.status_code == 404
    assert empty_denied_observer_window.json()["detail"] == "Coverage evidence not found"


def test_coverage_projection_grows_only_from_evidence_and_is_content_addressed(
    db_session: Session,
    project: Project,
    admin_client: TestClient,
) -> None:
    room, model = _ready_room_model(db_session, project)
    run, observer = _coverage_run(db_session, project=project, target=room)
    start = datetime(2026, 8, 25, 12, 0, tzinfo=timezone.utc)
    for index in range(2):
        _record_ray(
            db_session,
            project=project,
            model_id=model.id,
            run=run,
            frame_id=room.id,
            observer_id=observer.id,
            index=index,
            observed_at=start + timedelta(seconds=index),
        )
    other_run, other_observer = _coverage_run(db_session, project=project, target=room)
    _record_ray(
        db_session,
        project=project,
        model_id=model.id,
        run=other_run,
        frame_id=room.id,
        observer_id=other_observer.id,
        index=5,
        observed_at=start,
    )
    db_session.commit()

    first = admin_client.get(
        f"/api/network/site-models/{model.id}/coverage-projection",
        params={
            "frame_entity_id": str(room.id),
            "observer_entity_id": str(observer.id),
            "observed_before_epoch_seconds": start.timestamp(),
            "resolution_m": 1.0,
        },
    )
    assert first.status_code == 200, first.text
    first_payload = first.json()
    assert first_payload["algorithm"] == "lodge.coverage-occupancy.v1"
    assert first_payload["ray_count"] == 1
    assert first_payload["cell_count"] == 2
    assert first_payload["frontier_count"] == 2
    assert [cell["index"] for cell in first_payload["cells"]] == [
        [0, 0, 0],
        [1, 0, 0],
    ]
    assert {cell["state"] for cell in first_payload["cells"]} == {"free"}
    assert first_payload["frame_entity_id"] == str(room.id)
    assert first_payload["observer_entity_id"] == str(observer.id)
    assert first_payload["source_operation_run_id"] is None
    assert first_payload["observer_tracks"] == [
        {
            "observer_entity_id": str(observer.id),
            "source_operation_run_id": str(run.id),
            "sample_count": 1,
            "samples": [
                {
                    "observed_at": start.isoformat(),
                    "position_m": [0.0, 0.0, 0.5],
                }
            ],
        }
    ]
    assert len(first_payload["source_evidence_hash"]) == 64
    assert len(first_payload["projection_hash"]) == 64

    complete = admin_client.get(
        f"/api/network/site-models/{model.id}/coverage-projection",
        params={
            "frame_entity_id": str(room.id),
            "source_operation_run_id": str(run.id),
            "observed_before_epoch_seconds": (start + timedelta(seconds=1)).timestamp(),
            "resolution_m": 1.0,
        },
    )
    assert complete.status_code == 200, complete.text
    complete_payload = complete.json()
    assert complete_payload["ray_count"] == 2
    assert complete_payload["cell_count"] == 3
    assert complete_payload["frontier_count"] == 2
    assert [cell["index"] for cell in complete_payload["cells"]] == [
        [0, 0, 0],
        [1, 0, 0],
        [2, 0, 0],
    ]
    assert [cell["state"] for cell in complete_payload["cells"]] == [
        "free",
        "free",
        "occupied",
    ]
    assert all(frontier["index"] != [2, 0, 0] for frontier in complete_payload["frontiers"])
    assert complete_payload["projection_hash"] != first_payload["projection_hash"]
    repeated = admin_client.get(
        f"/api/network/site-models/{model.id}/coverage-projection",
        params={
            "frame_entity_id": str(room.id),
            "source_operation_run_id": str(run.id),
            "observed_before_epoch_seconds": (start + timedelta(seconds=1)).timestamp(),
            "resolution_m": 1.0,
        },
    )
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["projection_hash"] == complete_payload["projection_hash"]

    unknown_frame = admin_client.get(
        f"/api/network/site-models/{model.id}/coverage-projection",
        params={"frame_entity_id": str(uuid.uuid4())},
    )
    assert unknown_frame.status_code == 404
    assert unknown_frame.json()["detail"] == "Coverage evidence not found"


def test_coverage_projection_refuses_incomplete_in_request_result(
    db_session: Session,
    project: Project,
    admin_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    room, model = _ready_room_model(db_session, project)
    run, observer = _coverage_run(db_session, project=project, target=room)
    start = datetime(2026, 8, 25, 12, 0, tzinfo=timezone.utc)
    for index in range(2):
        _record_ray(
            db_session,
            project=project,
            model_id=model.id,
            run=run,
            frame_id=room.id,
            observer_id=observer.id,
            index=index,
            observed_at=start + timedelta(seconds=index),
        )
    db_session.commit()
    monkeypatch.setattr(
        "backend.api.network.site_model_coverage.MAX_COVERAGE_PROJECTION_RAYS",
        1,
    )

    response = admin_client.get(
        f"/api/network/site-models/{model.id}/coverage-projection",
        params={
            "frame_entity_id": str(room.id),
            "observed_before_epoch_seconds": (start + timedelta(seconds=1)).timestamp(),
        },
    )

    assert response.status_code == 413
    assert "narrow its time, frame, observer, or operation window" in response.json()["detail"]

    monkeypatch.setattr(
        "backend.api.network.site_model_coverage.MAX_COVERAGE_PROJECTION_RAYS",
        50_000,
    )
    monkeypatch.setattr(
        "backend.api.network.site_model_coverage.MAX_COVERAGE_PROJECTION_CELLS",
        1,
    )
    cell_limited = admin_client.get(
        f"/api/network/site-models/{model.id}/coverage-projection",
        params={
            "frame_entity_id": str(room.id),
            "observed_before_epoch_seconds": start.timestamp(),
            "resolution_m": 1.0,
        },
    )
    assert cell_limited.status_code == 413
    assert "observed-cell limit" in cell_limited.json()["detail"]
