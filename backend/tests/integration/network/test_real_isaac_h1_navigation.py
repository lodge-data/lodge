from __future__ import annotations

import json
import os
import threading
import uuid
from pathlib import Path

import pytest
from sqlmodel import Session, col, select

from backend.config import settings
from backend.config.external_tasks import ExternalTaskEndpoint
from backend.core.files.persistence import create_file_asset
from backend.core.ontology.registry.core import create_entity
from backend.models.file_asset import FileAsset
from backend.models.knowledge.site_models import (
    SpatialFrameTransform,
    SpatialObservationEvidence,
    SpatialWorldSnapshot,
)
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.object_storage import get_object_storage
from backend.modules.ontology.projection.contract import (
    complete_projection_run,
    start_projection_run,
)
from backend.modules.ontology.spatial.geometry import bind_glb_geometry
from backend.modules.ontology.spatial.placements import place_entity, set_frame_transform
from backend.modules.ontology.spatial.snapshot_integrity import verify_spatial_world_snapshot
from backend.scripts.seeds.seed_site_model_demo import _glb
from backend.tests.support import external_task_world_helpers
from backend.tests.support.alert_seed_helpers import operational_facility_type
from backend.tests.integration.network.test_spatial_placements import _ready_room_model
from backend.tests.support.isaac_active_perception_tasking_helpers import (
    create_external_operation,
    execute_external_operation,
)
from integrations.isaac_sim.bridge_server import BridgeHTTPServer, TaskStore

ISAAC_PYTHON_ENV = "LODGE_REAL_ISAAC_PYTHON"
H1_VISUAL_GLB_ENV = "LODGE_REAL_ISAAC_H1_VISUAL_GLB"


@pytest.mark.skipif(
    not os.environ.get(ISAAC_PYTHON_ENV) or not os.environ.get(H1_VISUAL_GLB_ENV),
    reason=f"real Isaac visual gate requires {ISAAC_PYTHON_ENV} and {H1_VISUAL_GLB_ENV}",
)
def test_lodge_operation_replays_learned_h1_without_mutating_reality(
    db_session: Session,
    project: Project,
    admin_user,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    isaac_python = Path(os.path.abspath(os.environ[ISAAC_PYTHON_ENV]))
    if not isaac_python.is_file():
        pytest.fail(f"real Isaac Python is unavailable: {isaac_python}")
    h1_visual_path = Path(os.path.abspath(os.environ[H1_VISUAL_GLB_ENV]))
    if not h1_visual_path.is_file():
        pytest.fail(f"real H1 visual GLB is unavailable: {h1_visual_path}")
    room, model = _ready_room_model(db_session, project)
    external_task_world_helpers.prepare_site_model_source(db_session, model)
    operational_facility_type(db_session, project, name="mobile_robot")
    operational_facility_type(db_session, project, name="navigation_obstacle")
    projection_run, envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=uuid.uuid4(),
        trigger_kind="test",
        projector_id="real_isaac_h1_navigation",
        write_scope="test:real_isaac_h1_navigation",
    )
    walker = create_entity(
        db_session,
        project.id,
        "mobile_robot",
        "Governed H1 walker",
        properties={
            "physical_capabilities": ["learned_locomotion"],
            "physical_dimensions_m": [0.7, 0.4, 1.8],
        },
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
        "Governed navigation obstacle",
        projection_envelope=envelope,
    )
    place_entity(
        db_session,
        model=model,
        entity=destination,
        x_m=2.5,
        y_m=0.0,
        z_m=0.0,
        observed_at=None,
        projection_envelope=envelope,
        dimensions_m=(0.2, 0.2, 0.02),
    )
    h1_visual_file = create_file_asset(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        created_by=project.owner_id,
        data=h1_visual_path.read_bytes(),
        filename="unitree-h1.glb",
        content_type="model/gltf-binary",
    )
    bind_glb_geometry(
        db_session,
        model=model,
        entity=walker,
        source_file=h1_visual_file,
        projection_envelope=envelope,
    )
    set_frame_transform(
        db_session,
        model=model,
        child=walker,
        parent=room,
        position_m=(0.0, 0.0, 0.0),
        observed_at=None,
        projection_envelope=envelope,
    )
    obstacle_file = create_file_asset(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        created_by=project.owner_id,
        data=_glb(boxes=[(0.0, 0.0, 0.0, 0.3, 0.3, 1.5)]),
        filename="navigation-obstacle.glb",
        content_type="model/gltf-binary",
    )
    bind_glb_geometry(
        db_session,
        model=model,
        entity=obstacle,
        source_file=obstacle_file,
        projection_envelope=envelope,
    )
    set_frame_transform(
        db_session,
        model=model,
        child=obstacle,
        parent=room,
        position_m=(1.2, 0.0, 0.0),
        observed_at=None,
        projection_envelope=envelope,
    )
    complete_projection_run(db_session, projection_run)
    operation = create_external_operation(
        db_session,
        project=project,
        actor_id=admin_user.id,
        name="real_h1_learned_navigation",
        config={
            "roles": [
                {"name": "walker", "entity_refs": ["target"]},
                {"name": "goal", "entity_refs": [f"entity:{destination.id}"]},
            ],
            "driver": "external_task",
            "endpoint_id": "real-isaac-h1",
            "task_type": "isaac.h1.navigate.v1",
            "site_model_id": str(model.id),
            "task_timeout_seconds": 900,
            "poll_interval_seconds": 0.25,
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
            "result_metric_requirements": [
                {
                    "name": "goal_error_m",
                    "display_name": "Final goal error",
                    "unit": "m",
                    "maximum": 0.2,
                },
                {
                    "name": "duration_seconds",
                    "display_name": "Execution time",
                    "unit": "s",
                    "maximum": 60.0,
                },
            ],
        },
    )
    runner = Path(__file__).resolve().parents[4] / "integrations" / "isaac_sim" / "h1_navigate.py"
    token = "real-isaac-h1-test-token-that-is-at-least-32-characters"
    store = TaskStore(
        state_dir=tmp_path / "bridge",
        isaac_python=isaac_python,
        runners={"isaac.h1.navigate.v1": runner},
        startup_timeout_seconds=90,
        execution_timeout_seconds=900,
    )
    server = BridgeHTTPServer(("127.0.0.1", 0), store=store, token=token)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setattr(
        settings,
        "external_task_endpoints",
        {
            "real-isaac-h1": ExternalTaskEndpoint(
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
        run, result, queued = execute_external_operation(
            db_session,
            operation=operation,
            target=walker,
            actor_id=admin_user.id,
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert queued["roles"] == {
        "goal": [str(destination.id)],
        "walker": [str(walker.id)],
    }
    assert result["task_id"] == str(run.id)
    assert result["task_type"] == "isaac.h1.navigate.v1"
    snapshot = db_session.get(SpatialWorldSnapshot, uuid.UUID(result["world_snapshot_id"]))
    assert snapshot is not None and verify_spatial_world_snapshot(snapshot)
    assert snapshot.source_operation_run_id == run.id
    controller = result["result"]
    assert controller["operation_run_id"] == str(run.id)
    assert controller["world_snapshot"] == {
        "id": str(snapshot.id),
        "sha256": snapshot.content_hash,
    }
    assert controller["mobile_resource_entity_id"] == str(walker.id)
    assert controller["destination_entity_id"] == str(destination.id)
    assert controller["final_planar_error_m"] <= controller["position_tolerance_m"]
    assert result["result_metric_evaluation"] == {
        "schema": "lodge.external-task-metric-evaluation.v1",
        "status": "passed",
        "metrics": [
            {
                "name": "goal_error_m",
                "display_name": "Final goal error",
                "unit": "m",
                "maximum": 0.2,
                "value": pytest.approx(controller["final_planar_error_m"]),
                "passed": True,
            },
            {
                "name": "duration_seconds",
                "display_name": "Execution time",
                "unit": "s",
                "maximum": 60.0,
                "value": pytest.approx(controller["simulation_time_s"]),
                "passed": True,
            },
        ],
    }
    assert controller["navigation"]["reached_goal"] is True
    assert controller["navigation"]["plans"][0]["path"]["direct_path"] is False
    planned_obstacles = controller["navigation"]["plans"][0]["path"]["obstacles"]
    assert [item["entity_id"] for item in planned_obstacles] == [str(obstacle.id)]
    assert planned_obstacles[0]["geometry_kind"] == "glb"
    assert len(controller["navigation"]["plans"][0]["path"]["waypoints_xy_m"]) > 2
    assert controller["inference_count"] > 0
    assert result["observation_count"] == 0
    evidence = db_session.exec(
        select(SpatialObservationEvidence).where(
            col(SpatialObservationEvidence.source_operation_run_id) == run.id
        )
    ).all()
    assert evidence == []
    observed_transforms = db_session.exec(
        select(SpatialFrameTransform)
        .where(col(SpatialFrameTransform.child_entity_id) == walker.id)
        .where(col(SpatialFrameTransform.observed_at).is_not(None))
    ).all()
    assert observed_transforms == []
    outcome = result["spatial_outcome"]
    assert controller["spatial_outcome_artifact"] == "spatial-outcome.json"
    assert outcome["schema"] == "lodge.spatial-outcome.v2"
    assert outcome["frame_entity_id"] == str(room.id)
    assert outcome["duration_seconds"] == pytest.approx(controller["simulation_time_s"])
    assert [trajectory["entity_id"] for trajectory in outcome["trajectories"]] == [str(walker.id)]
    trajectory = outcome["trajectories"][0]["samples"]
    assert len(trajectory) > 2
    assert trajectory[0]["offset_seconds"] == 0
    assert trajectory[-1]["offset_seconds"] == pytest.approx(outcome["duration_seconds"])
    assert trajectory[0]["position_m"] == pytest.approx([0.0, 0.0, 0.0])
    measured_displacement = [
        controller["final_position_m"][index] - controller["start_position_m"][index]
        for index in range(3)
    ]
    assert trajectory[-1]["position_m"] == pytest.approx(measured_displacement)
    assert outcome["sensor_views"] == []
    assert outcome["contacts"] == []
    articulation = outcome["articulations"][0]
    assert articulation["entity_id"] == str(walker.id)
    assert len(articulation["nodes"]) >= 10
    assert all(
        node["node_path"] and len(node["samples"]) == len(trajectory)
        for node in articulation["nodes"]
    )
    assert all(
        node["samples"][0]["offset_seconds"] == 0
        and node["samples"][-1]["offset_seconds"] == pytest.approx(outcome["duration_seconds"])
        for node in articulation["nodes"]
    )
    assert any(
        node["samples"][0]["orientation_quaternion_xyzw"]
        != pytest.approx(node["samples"][-1]["orientation_quaternion_xyzw"])
        for node in articulation["nodes"]
    )
    body_radius_m = ((0.7**2 + 0.4**2) ** 0.5) / 2
    unsafe_minimum = (1.2 - 0.15 - body_radius_m, -0.15 - body_radius_m)
    unsafe_maximum = (1.2 + 0.15 + body_radius_m, 0.15 + body_radius_m)
    assert all(
        not (
            unsafe_minimum[0] < sample["position_m"][0] < unsafe_maximum[0]
            and unsafe_minimum[1] < sample["position_m"][1] < unsafe_maximum[1]
        )
        for sample in trajectory
    )
    assert [output["name"] for output in result["output_artifacts"]] == [
        "task-report.json",
        "navigation-plan-evidence.json",
        "learned-motion-evidence.tar",
        "spatial-outcome.json",
    ]
    output_files = [
        db_session.get(FileAsset, uuid.UUID(output["file_id"]))
        for output in result["output_artifacts"]
    ]
    assert all(file is not None for file in output_files)
    report = output_files[0]
    assert report is not None
    assert json.loads(get_object_storage().get(report.blob_key)) == {
        key: value for key, value in controller.items() if key != "output_artifacts"
    }
    navigation_file = output_files[1]
    assert navigation_file is not None
    assert (
        json.loads(get_object_storage().get(navigation_file.blob_key)) == controller["navigation"]
    )
    spatial_outcome_file = output_files[3]
    assert spatial_outcome_file is not None
    assert json.loads(get_object_storage().get(spatial_outcome_file.blob_key)) == outcome
