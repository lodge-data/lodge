from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.config import settings
from backend.config.external_tasks import ExternalTaskEndpoint
from backend.core.ontology.registry.core import create_entity
from backend.models.knowledge.site_models import (
    SpatialFrameTransform,
    SpatialObservationEvidence,
    SpatialWorldSnapshot,
)
from backend.models.knowledge.spatial_coverage import SpatialCoverageEvidence
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import (
    complete_projection_run,
    start_projection_run,
)
from backend.modules.ontology.spatial.placements import place_entity
from backend.modules.ontology.spatial.snapshot_integrity import verify_spatial_world_snapshot
from backend.tests.support import external_task_world_helpers
from backend.tests.support.alert_seed_helpers import operational_facility_type
from backend.tests.integration.operations.test_external_task_snapshot_replanning import _snapshot_position
from backend.tests.integration.network.test_spatial_placements import _ready_room_model
from backend.tests.support.isaac_active_perception_tasking_helpers import (
    create_external_operation,
    execute_external_operation,
)
from integrations.isaac_sim.bridge_server import BridgeHTTPServer, TaskStore
from integrations.isaac_sim.evaluator_world import SCHEMA as EVALUATOR_WORLD_SCHEMA

ISAAC_PYTHON_ENV = "LODGE_REAL_ISAAC_PYTHON"
PHYSICAL_OBSTACLE_POSITION_M = [1.2, 0.0, 0.75]


@pytest.mark.skipif(
    not os.environ.get(ISAAC_PYTHON_ENV),
    reason=f"real Isaac gate requires {ISAAC_PYTHON_ENV}",
)
def test_sensor_corrected_obstacle_changes_the_next_learned_h1_route(
    db_session: Session,
    project: Project,
    admin_user,
    admin_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    isaac_python = Path(os.path.abspath(os.environ[ISAAC_PYTHON_ENV]))
    if not isaac_python.is_file():
        pytest.fail(f"real Isaac Python is unavailable: {isaac_python}")

    room, model = _ready_room_model(db_session, project)
    external_task_world_helpers.prepare_site_model_source(db_session, model)
    for name in ("mobile_robot", "sensor", "navigation_obstacle"):
        operational_facility_type(db_session, project, name=name)
    setup_run, envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=uuid.uuid4(),
        trigger_kind="test",
        projector_id="real_isaac_discovered_obstacle",
        write_scope="test:real_isaac_discovered_obstacle",
    )
    walker = create_entity(
        db_session,
        project.id,
        "mobile_robot",
        "Governed H1 walker",
        properties={"physical_capabilities": ["learned_locomotion"]},
        projection_envelope=envelope,
    )
    destination = create_entity(
        db_session,
        project.id,
        "waypoint",
        "Navigation destination",
        projection_envelope=envelope,
    )
    obstacle = create_entity(
        db_session,
        project.id,
        "navigation_obstacle",
        "Tracked navigation obstacle",
        projection_envelope=envelope,
    )
    observer = create_entity(
        db_session,
        project.id,
        "sensor",
        "Fixed aisle observer",
        properties={"physical_capabilities": ["observe", "relocalize"]},
        projection_envelope=envelope,
    )
    stale_obstacle_position = [1.2, 2.0, 0.75]
    for entity, position, dimensions in (
        (walker, [0.0, 0.0, 0.0], [0.7, 0.4, 1.8]),
        (destination, [2.5, 0.0, 0.0], [0.2, 0.2, 0.02]),
        (obstacle, stale_obstacle_position, [0.3, 0.3, 1.5]),
        (observer, [1.2, -2.0, 0.75], [0.08, 0.08, 0.08]),
    ):
        place_entity(
            db_session,
            model=model,
            entity=entity,
            x_m=position[0],
            y_m=position[1],
            z_m=position[2],
            observed_at=None,
            projection_envelope=envelope,
            dimensions_m=dimensions,
        )
    complete_projection_run(db_session, setup_run)

    shared = {
        "driver": "external_task",
        "endpoint_id": "real-isaac-discovery",
        "site_model_id": str(model.id),
        "task_timeout_seconds": 900,
        "poll_interval_seconds": 0.25,
    }
    sensing_operation = create_external_operation(
        db_session,
        project=project,
        actor_id=admin_user.id,
        name="real_isaac_observe_world",
        config={
            **shared,
            "task_type": "isaac.world.observe.v1",
            "roles": [
                {"name": "subject", "entity_refs": ["target"]},
                {"name": "observers", "entity_refs": [f"entity:{observer.id}"]},
                {"name": "targets", "entity_refs": [f"entity:{obstacle.id}"]},
            ],
            "task_parameters": {
                "observation_frames": 30,
                "line_of_sight_sensor": {
                    "observer_role": "observers",
                    "local_forward": [0.0, 1.0, 0.0],
                    "field_of_view_degrees": 40.0,
                    "max_range_m": 4.0,
                    "sample_interval_frames": 10,
                    "confidence": 0.95,
                    "measurement_model": {
                        "seed": 3901,
                        "dropout_probability": 0.0,
                        "position_noise_max_m": 0.0,
                    },
                    "coverage_ray_grid": {
                        "horizontal_ray_count": 3,
                        "vertical_field_of_view_degrees": 0.0,
                        "vertical_ray_count": 1,
                    },
                },
            },
            "observation_requirements": [
                {
                    "observed_role": "targets",
                    "observer_role": "observers",
                    "minimum_observations_per_entity": 2,
                    "minimum_distinct_observers": 1,
                    "allow_ambiguous_identity": False,
                }
            ],
        },
    )
    navigation_operation = create_external_operation(
        db_session,
        project=project,
        actor_id=admin_user.id,
        name="real_h1_navigate_discovered_world",
        config={
            **shared,
            "task_type": "isaac.h1.navigate.v1",
            "roles": [
                {"name": "walker", "entity_refs": ["target"]},
                {"name": "goal", "entity_refs": [f"entity:{destination.id}"]},
            ],
            "task_parameters": {
                "mobile_resource_role": "walker",
                "destination_role": "goal",
                "maximum_physics_steps": 4_000,
                "observation_interval_steps": 20,
                "position_tolerance_m": 0.2,
                "additional_path_clearance_m": 0.2,
                "minimum_progress_m": 0.01,
                "stalled_observation_limit": 80,
                "maximum_replans": 2,
            },
        },
    )

    evaluator_path, evaluator_hash = _evaluator_world(tmp_path, obstacle.id)
    monkeypatch.setenv("LODGE_ISAAC_EVALUATOR_WORLD", str(evaluator_path))
    monkeypatch.setenv("LODGE_ISAAC_EVALUATOR_WORLD_SHA256", evaluator_hash)
    root = Path(__file__).resolve().parents[4]
    store = TaskStore(
        state_dir=tmp_path / "bridge",
        isaac_python=isaac_python,
        runners={
            "isaac.world.observe.v1": root / "integrations" / "isaac_sim" / "world_observe.py",
            "isaac.h1.navigate.v1": root / "integrations" / "isaac_sim" / "h1_navigate.py",
        },
        startup_timeout_seconds=90,
        execution_timeout_seconds=900,
    )
    token = "real-isaac-discovery-token-that-is-at-least-32-characters"
    server = BridgeHTTPServer(("127.0.0.1", 0), store=store, token=token)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setattr(
        settings,
        "external_task_endpoints",
        {
            "real-isaac-discovery": ExternalTaskEndpoint(
                url=f"http://127.0.0.1:{server.server_address[1]}",
                token=token,
            )
        },
    )
    monkeypatch.setattr(
        "backend.modules.ontology.operations.worker_dispatch.schedule_operation_worker",
        lambda *_args, **_kwargs: None,
    )

    try:
        sensing_run, sensing_result, sensing_queued = execute_external_operation(
            db_session,
            operation=sensing_operation,
            target=walker,
            actor_id=admin_user.id,
        )
        assert sensing_queued["roles"] == {
            "observers": [str(observer.id)],
            "subject": [str(walker.id)],
            "targets": [str(obstacle.id)],
        }
        assert sensing_result["result"]["controller"] == "OntologySensorFleet"
        assert sensing_result["result"]["environment_observation_count"] >= 2
        assert sensing_result["result"]["coverage_ray_observation_count"] == 9
        coverage_rows = list(
            db_session.exec(
                select(SpatialCoverageEvidence).where(
                    col(SpatialCoverageEvidence.source_operation_run_id) == sensing_run.id
                )
            ).all()
        )
        assert len(coverage_rows) == 9
        assert {row.frame_entity_id for row in coverage_rows} == {room.id}
        assert {row.observer_entity_id for row in coverage_rows} == {observer.id}
        assert "occupied" in {row.terminal_kind for row in coverage_rows}
        db_session.commit()
        coverage_response = admin_client.get(
            f"/api/network/site-models/{model.id}/coverage-rays",
            params={"limit": 100},
        )
        assert coverage_response.status_code == 200, coverage_response.text
        coverage_replay = coverage_response.json()
        assert coverage_replay["has_more"] is False
        assert coverage_replay["next_cursor"] is None
        assert len(coverage_replay["items"]) == 9
        assert {item["id"] for item in coverage_replay["items"]} == {
            str(row.id) for row in coverage_rows
        }
        assert {item["source_operation_run_id"] for item in coverage_replay["items"]} == {
            str(sensing_run.id)
        }
        coverage_replay_sha256 = hashlib.sha256(
            json.dumps(coverage_replay, separators=(",", ":"), sort_keys=True).encode("utf-8")
        ).hexdigest()
        requirement = sensing_result["observation_requirements"][0]
        assert requirement["satisfied"] is True
        requirement_entity = requirement["entities"][0]
        assert requirement_entity["entity_id"] == str(obstacle.id)
        assert requirement_entity["observation_count"] == 3
        assert requirement_entity["distinct_observer_entity_ids"] == [str(observer.id)]
        stale_snapshot = db_session.get(
            SpatialWorldSnapshot,
            uuid.UUID(sensing_result["world_snapshot_id"]),
        )
        assert stale_snapshot is not None and verify_spatial_world_snapshot(stale_snapshot)
        assert _snapshot_position(stale_snapshot, obstacle.id) == pytest.approx(
            stale_obstacle_position
        )
        sensing_task = store.get(str(sensing_run.id))
        assert sensing_task.process is not None
        sensing_task.process.wait(timeout=30)
        time.sleep(5)

        navigation_run, navigation_result, _navigation_queued = execute_external_operation(
            db_session,
            operation=navigation_operation,
            target=walker,
            actor_id=admin_user.id,
        )
        corrected_snapshot = db_session.get(
            SpatialWorldSnapshot,
            uuid.UUID(navigation_result["world_snapshot_id"]),
        )
        assert corrected_snapshot is not None and verify_spatial_world_snapshot(corrected_snapshot)
        assert corrected_snapshot.content_hash != stale_snapshot.content_hash
        corrected_position = _snapshot_position(corrected_snapshot, obstacle.id)
        assert corrected_position == pytest.approx(PHYSICAL_OBSTACLE_POSITION_M)
        corrected_obstacle = next(
            entity
            for entity in corrected_snapshot.snapshot["entities"]
            if entity["id"] == str(obstacle.id)
        )
        obstacle_evidence = list(
            db_session.exec(
                select(SpatialObservationEvidence)
                .where(SpatialObservationEvidence.source_operation_run_id == sensing_run.id)
                .where(SpatialObservationEvidence.resolved_entity_id == obstacle.id)
            ).all()
        )
        assert len(obstacle_evidence) == 3
        latest_obstacle_locator = max(
            (row.source_locator for row in obstacle_evidence),
            key=lambda locator: int(locator["effect_index"]),
        )
        assert corrected_obstacle["frame"]["source_locator"] == latest_obstacle_locator
        controller = navigation_result["result"]
        assert navigation_result["observation_count"] == 0
        assert (
            db_session.exec(
                select(SpatialObservationEvidence).where(
                    col(SpatialObservationEvidence.source_operation_run_id) == navigation_run.id
                )
            ).all()
            == []
        )
        assert (
            db_session.exec(
                select(SpatialFrameTransform)
                .where(col(SpatialFrameTransform.child_entity_id) == walker.id)
                .where(col(SpatialFrameTransform.observed_at).is_not(None))
            ).all()
            == []
        )
        assert navigation_result["spatial_outcome"] == controller["spatial_outcome"]
        assert controller["navigation"]["reached_goal"] is True
        path = controller["navigation"]["plans"][0]["path"]
        assert path["direct_path"] is False
        planned_obstacles = {row["entity_id"]: row for row in path["obstacles"]}
        assert str(obstacle.id) in planned_obstacles
        assert planned_obstacles[str(obstacle.id)]["minimum_xy_m"] == pytest.approx(
            [1.2 - 0.15 - path["clearance_m"], -0.15 - path["clearance_m"]]
        )
        assert controller["final_planar_error_m"] <= controller["position_tolerance_m"]
        if result_path := os.environ.get("LODGE_REAL_ISAAC_RESULT_PATH"):
            navigation_task = store.get(str(navigation_run.id))
            _write_result(
                Path(result_path),
                {
                    "corrected_obstacle_position_m": corrected_position,
                    "corrected_snapshot_hash": corrected_snapshot.content_hash,
                    "corrected_snapshot_id": str(corrected_snapshot.id),
                    "coverage_ray_count": len(coverage_rows),
                    "coverage_replay_sha256": coverage_replay_sha256,
                    "evaluator_world_sha256": evaluator_hash,
                    "final_planar_error_m": controller["final_planar_error_m"],
                    "navigation_operation_run_id": str(navigation_run.id),
                    "navigation_path": path,
                    "navigation_request_sha256": _sha256_file(
                        navigation_task.directory / "request.json"
                    ),
                    "sensing_operation_run_id": str(sensing_run.id),
                    "sensing_request_sha256": _sha256_file(sensing_task.directory / "request.json"),
                    "stale_obstacle_position_m": stale_obstacle_position,
                    "stale_snapshot_hash": stale_snapshot.content_hash,
                    "stale_snapshot_id": str(stale_snapshot.id),
                    "status": "passed",
                },
            )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _evaluator_world(directory: Path, obstacle_id: uuid.UUID) -> tuple[Path, str]:
    payload = {
        "entities": [
            {
                "entity_id": str(obstacle_id),
                "orientation_quaternion_xyzw": [0.0, 0.0, 0.0, 1.0],
                "position_m": PHYSICAL_OBSTACLE_POSITION_M,
            }
        ],
        "identity_assumption": "externally_resolvable",
        "schema": EVALUATOR_WORLD_SCHEMA,
        "world_id": "discovered-obstacle-navigation-test",
    }
    content = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    path = directory / "evaluator-world.json"
    path.write_bytes(content)
    return path, hashlib.sha256(content).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _write_result(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
