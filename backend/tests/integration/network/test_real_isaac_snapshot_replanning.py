from __future__ import annotations

import json
import math
import os
import threading
import time
import uuid
from pathlib import Path

import pytest
from sqlmodel import Session

from backend.config import settings
from backend.config.external_tasks import ExternalTaskEndpoint
from backend.core.ontology.registry.core import create_entity
from backend.models.knowledge.site_models import SpatialWorldSnapshot
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.operations.object_state import current_state_for_entity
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
    PHYSICAL_ITEM_POSITION_M,
    active_sensor,
    create_external_operation,
    evaluator_world,
    execute_external_operation,
    sha256_file,
)
from integrations.isaac_sim.bridge_server import BridgeHTTPServer, TaskStore

ISAAC_PYTHON_ENV = "LODGE_REAL_ISAAC_PYTHON"


@pytest.mark.skipif(
    not os.environ.get(ISAAC_PYTHON_ENV),
    reason=f"real Isaac gate requires {ISAAC_PYTHON_ENV}",
)
def test_persisted_sensor_pose_drives_the_next_real_isaac_process(
    db_session: Session,
    project: Project,
    admin_user,
    monkeypatch,
    tmp_path: Path,
) -> None:
    isaac_python = Path(os.path.abspath(os.environ[ISAAC_PYTHON_ENV]))
    if not isaac_python.is_file():
        pytest.fail(f"real Isaac Python is unavailable: {isaac_python}")

    room, model = _ready_room_model(db_session, project)
    external_task_world_helpers.prepare_site_model_source(db_session, model)
    robot_type = operational_facility_type(db_session, project, name="mobile_robot")
    sensor_type = operational_facility_type(db_session, project, name="sensor")
    for definition in (robot_type, sensor_type):
        definition.operational_config = {
            "enabled": True,
            "initial_state": "available",
            "states": [
                {"name": "available", "display_name": "Available"},
                {"name": "reserved", "display_name": "Reserved"},
            ],
        }
        db_session.add(definition)
    setup_run, envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=uuid.uuid4(),
        trigger_kind="test",
        projector_id="real_isaac_replanning_fixture",
        write_scope="test:real_isaac_replanning",
    )
    robot = create_entity(
        db_session,
        project.id,
        "mobile_robot",
        "Franka arm",
        properties={"physical_capabilities": ["manipulate", "transport"]},
        projection_envelope=envelope,
    )
    robot_decoy = create_entity(
        db_session,
        project.id,
        "mobile_robot",
        "Backup arm without manipulation",
        properties={"physical_capabilities": ["transport"]},
        projection_envelope=envelope,
    )
    item = create_entity(
        db_session,
        project.id,
        "object",
        "Tracked payload",
        projection_envelope=envelope,
    )
    destination = create_entity(
        db_session,
        project.id,
        "surface",
        "Delivery target",
        projection_envelope=envelope,
    )
    observer_primary = create_entity(
        db_session,
        project.id,
        "sensor",
        "Primary observer",
        properties={"physical_capabilities": ["observe", "relocalize"]},
        projection_envelope=envelope,
    )
    observer_secondary = create_entity(
        db_session,
        project.id,
        "sensor",
        "Secondary observer",
        properties={"physical_capabilities": ["observe", "relocalize"]},
        projection_envelope=envelope,
    )
    observer_decoy = create_entity(
        db_session,
        project.id,
        "sensor",
        "Observer without relocalization",
        properties={"physical_capabilities": ["observe"]},
        projection_envelope=envelope,
    )
    initial_item_position = [0.4, 0.2, 0.0258]
    for entity, position, dimensions in (
        (robot, [0.0, 0.0, 0.0], [0.6, 0.6, 0.9]),
        (item, initial_item_position, [0.0515, 0.0515, 0.0515]),
        (destination, [-0.3, 0.2, 0.04], [0.3, 0.3, 0.04]),
        (observer_primary, [-0.4, -0.4, 0.8], [0.08, 0.08, 0.08]),
        (observer_secondary, [0.35, -0.35, 0.75], [0.08, 0.08, 0.08]),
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

    shared_config = {
        "roles": [
            {
                "name": "manipulator",
                "selector": {
                    "entity_types": ["mobile_robot"],
                    "capability_property": "physical_capabilities",
                    "required_capabilities": ["manipulate", "transport"],
                    "count": 1,
                },
                "required_states": ["available"],
                "reservation": {
                    "state": "reserved",
                    "on_success": "available",
                    "on_failure": "available",
                    "on_cancel": "available",
                },
            },
            {"name": "payload", "entity_refs": [f"entity:{item.id}"]},
            {"name": "destination", "entity_refs": [f"entity:{destination.id}"]},
            {
                "name": "observers",
                "selector": {
                    "entity_types": ["sensor"],
                    "capability_property": "physical_capabilities",
                    "required_capabilities": ["observe", "relocalize"],
                    "count": 2,
                },
                "required_states": ["available"],
            },
        ],
        "driver": "external_task",
        "endpoint_id": "real-isaac",
        "task_type": "isaac.franka.pick_place.v1",
        "site_model_id": str(model.id),
        "task_timeout_seconds": 900,
        "poll_interval_seconds": 0.5,
    }
    sensor_fleet = [
        active_sensor(0, item.id, interval=30, seed=1701, noise_m=0.01),
        active_sensor(1, item.id, interval=20, seed=2903, noise_m=0.01),
    ]
    hold_offset = [0.78, -0.08, 0.0]
    sensing_operation = create_external_operation(
        db_session,
        project=project,
        actor_id=admin_user.id,
        name="real_isaac_sense_payload",
        config={
            **shared_config,
            "task_parameters": {
                "place_offset_m": hold_offset,
                "emit_payload_state_observations": False,
                "line_of_sight_sensor": sensor_fleet,
                "pre_action_perception": {"target_role": "payload", "frames": 60},
            },
            "observation_requirements": [
                {
                    "observed_role": "payload",
                    "observer_role": "observers",
                    "minimum_observations_per_entity": 2,
                    "minimum_distinct_observers": 2,
                    "allow_ambiguous_identity": False,
                }
            ],
        },
    )
    delivery_operation = create_external_operation(
        db_session,
        project=project,
        actor_id=admin_user.id,
        name="real_isaac_deliver_from_snapshot",
        config={
            **shared_config,
            "task_parameters": {"place_offset_m": [0.0, 0.0, 0.08]},
        },
    )

    evaluator_path, evaluator_hash = evaluator_world(tmp_path, item.id)
    monkeypatch.setenv("LODGE_ISAAC_EVALUATOR_WORLD", str(evaluator_path))
    monkeypatch.setenv("LODGE_ISAAC_EVALUATOR_WORLD_SHA256", evaluator_hash)
    runner = (
        Path(__file__).resolve().parents[4] / "integrations" / "isaac_sim" / "franka_pick_place.py"
    )
    token = "real-isaac-test-token-that-is-at-least-32-characters"
    store = TaskStore(
        state_dir=tmp_path / "bridge",
        isaac_python=isaac_python,
        runners={"isaac.franka.pick_place.v1": runner},
    )
    server = BridgeHTTPServer(("127.0.0.1", 0), store=store, token=token)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setattr(
        settings,
        "external_task_endpoints",
        {
            "real-isaac": ExternalTaskEndpoint(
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
            target=robot,
            actor_id=admin_user.id,
        )
        assert sensing_queued["roles"] == {
            "manipulator": [str(robot.id)],
            "payload": [str(item.id)],
            "destination": [str(destination.id)],
            "observers": [str(observer_primary.id), str(observer_secondary.id)],
        }
        assert sensing_queued["role_reservations"] == {
            "manipulator": [
                {
                    "entity_id": str(robot.id),
                    "from_state": "available",
                    "reserved_state": "reserved",
                    "status": "reserved",
                }
            ]
        }
        assert sensing_queued["role_selections"]["observers"]["rejected"] == [
            {
                "entity_id": str(observer_decoy.id),
                "reasons": [
                    {"kind": "missing_capabilities", "values": ["relocalize"]}
                ],
            }
        ]
        assert sensing_queued["role_selections"]["manipulator"]["rejected"] == [
            {
                "entity_id": str(robot_decoy.id),
                "reasons": [
                    {"kind": "missing_capabilities", "values": ["manipulate"]}
                ],
            }
        ]
        sensing_final_task = sensing_run.result["resource_task"]
        assert sensing_final_task["role_selections"]["manipulator"]["frozen"] is True
        assert sensing_final_task["role_selections"]["observers"]["frozen"] is True
        assert sensing_final_task["role_reservation_release"] == {
            "manipulator": [
                {
                    "entity_id": str(robot.id),
                    "reserved_state": "reserved",
                    "released_state": "available",
                    "status": "released",
                }
            ]
        }
        assert current_state_for_entity(db_session, robot) == "available"
        assert current_state_for_entity(db_session, observer_primary) == "available"
        assert current_state_for_entity(db_session, observer_secondary) == "available"
        requirement = sensing_result["observation_requirements"][0]
        assert requirement["satisfied"] is True
        assert len(requirement["entities"]) == 1
        requirement_entity = requirement["entities"][0]
        assert requirement_entity["entity_id"] == str(item.id)
        assert requirement_entity["observation_count"] >= 2
        assert requirement_entity["distinct_observer_entity_ids"] == sorted(
            [str(observer_primary.id), str(observer_secondary.id)]
        )
        assert requirement_entity["satisfied"] is True
        stale_snapshot = db_session.get(
            SpatialWorldSnapshot,
            uuid.UUID(sensing_result["world_snapshot_id"]),
        )
        assert stale_snapshot is not None
        assert _snapshot_position(stale_snapshot, item.id) == pytest.approx(initial_item_position)
        sensing_task = store.get(str(sensing_run.id))
        assert sensing_task.process is not None
        sensing_task.process.wait(timeout=30)
        time.sleep(5)

        delivery_run, delivery_result, delivery_queued = execute_external_operation(
            db_session,
            operation=delivery_operation,
            target=robot,
            actor_id=admin_user.id,
        )
        assert delivery_queued["role_selections"]["manipulator"]["selected_entity_ids"] == [
            str(robot.id)
        ]
        assert delivery_queued["role_selections"]["observers"]["selected_entity_ids"] == [
            str(observer_primary.id),
            str(observer_secondary.id),
        ]
        assert current_state_for_entity(db_session, robot) == "available"
        corrected_snapshot = db_session.get(
            SpatialWorldSnapshot,
            uuid.UUID(delivery_result["world_snapshot_id"]),
        )
        assert corrected_snapshot is not None
        assert verify_spatial_world_snapshot(stale_snapshot)
        assert verify_spatial_world_snapshot(corrected_snapshot)
        assert stale_snapshot.content_hash != corrected_snapshot.content_hash
        corrected_position = _snapshot_position(corrected_snapshot, item.id)
        assert math.dist(corrected_position, PHYSICAL_ITEM_POSITION_M) <= 0.05
        corrected_item = next(
            row for row in corrected_snapshot.snapshot["entities"] if row["id"] == str(item.id)
        )
        assert corrected_item["frame"]["source_locator"]["kind"] == "spatial_belief"
        corrected_belief = corrected_item["frame"]["belief"]
        included_observers = {
            row["source_locator"]["observer_entity_id"]
            for row in corrected_belief["evidence"]
            if row["included"]
        }
        assert included_observers == {
            str(observer_primary.id),
            str(observer_secondary.id),
        }

        request = store.get(str(delivery_run.id)).request
        assert "pre_action_perception" not in request["parameters"]
        assert "line_of_sight_sensor" not in request["parameters"]
        assert request["world_snapshot"]["id"] == str(corrected_snapshot.id)
        assert request["world_snapshot"]["content_hash"] == corrected_snapshot.content_hash
        assert request["roles"]["payload"][0]["position_m"] == pytest.approx(corrected_position)
        final_item = next(
            row
            for row in reversed(store.get(str(delivery_run.id)).observations)
            if row.get("entity_id") == str(item.id)
        )
        expected_delivery = [-0.3, 0.2, 0.12]
        final_error = math.dist(final_item["position_m"], expected_delivery)
        assert final_error <= 0.05
        assert sensing_result["observation_count"] > 0
        assert sensing_result["result"]["payload_state_observations"] is False
        assert delivery_result["result"]["pre_action_perception"] is None
        assert delivery_result["result"]["payload_state_observations"] is True
        assert "evaluator" not in json.dumps(request, separators=(",", ":"))
        if result_path := os.environ.get("LODGE_REAL_ISAAC_RESULT_PATH"):
            delivery_task = store.get(str(delivery_run.id))
            Path(result_path).write_text(
                json.dumps(
                    {
                        "code_revision": os.environ.get("LODGE_REAL_ISAAC_CODE_REVISION"),
                        "corrected_item_position_m": corrected_position,
                        "corrected_spatial_belief": corrected_belief,
                        "corrected_snapshot_hash": corrected_snapshot.content_hash,
                        "corrected_snapshot_id": str(corrected_snapshot.id),
                        "delivery_event_stream_sha256": sha256_file(delivery_task.events_path),
                        "delivery_operation_run_id": str(delivery_run.id),
                        "delivery_request_sha256": sha256_file(
                            delivery_task.directory / "request.json"
                        ),
                        "delivery_role_selections": delivery_queued["role_selections"],
                        "evaluator_world_sha256": evaluator_hash,
                        "final_delivery_error_m": final_error,
                        "final_item_position_m": final_item["position_m"],
                        "sensing_event_stream_sha256": sha256_file(sensing_task.events_path),
                        "sensing_observation_count": sensing_result["observation_count"],
                        "sensing_operation_run_id": str(sensing_run.id),
                        "sensing_request_sha256": sha256_file(
                            sensing_task.directory / "request.json"
                        ),
                        "sensing_observation_requirements": sensing_result[
                            "observation_requirements"
                        ],
                        "sensing_role_reservations": sensing_queued["role_reservations"],
                        "sensing_role_reservation_release": sensing_final_task[
                            "role_reservation_release"
                        ],
                        "sensing_role_selections": sensing_final_task["role_selections"],
                        "simulation_runtime": {
                            "isaac_version": sensing_result["result"]["isaac_version"],
                            "physics_device": sensing_result["result"]["physics_device"],
                            "gpu_dynamics": sensing_result["result"]["gpu_dynamics"],
                            "physics_dt_seconds": sensing_result["result"][
                                "physics_dt_seconds"
                            ],
                        },
                        "stale_item_position_m": initial_item_position,
                        "stale_snapshot_hash": stale_snapshot.content_hash,
                        "stale_snapshot_id": str(stale_snapshot.id),
                        "status": "passed",
                    },
                    indent=2,
                    sort_keys=True,
                )
                + "\n",
                encoding="utf-8",
            )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
