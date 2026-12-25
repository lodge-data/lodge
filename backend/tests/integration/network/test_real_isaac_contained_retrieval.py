from __future__ import annotations

import json
import math
import os
import threading
import uuid
from pathlib import Path

import pytest
from sqlmodel import Session, select

from backend.config import settings
from backend.config.external_tasks import ExternalTaskEndpoint
from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.files import create_verified_stream_file_asset
from backend.models.file_asset import FileAsset
from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.site_models import SpatialWorldSnapshot
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import (
    create_operation_run,
    execute_operation_run,
)
from backend.modules.ontology.operations.object_state import current_state_for_entity
from backend.modules.ontology.operations.resource_task import execute_resource_task
from backend.modules.ontology.spatial.snapshot_integrity import verify_spatial_world_snapshot
from backend.tests.support import external_task_world_helpers
from backend.tests.integration.operations.test_external_task_snapshot_replanning import _snapshot_position
from backend.tests.integration.network.test_spatial_placements import _ready_room_model
from backend.tests.support.isaac_active_perception_tasking_helpers import sha256_file
from backend.tests.support.isaac_contained_retrieval_helpers import (
    create_contained_retrieval_entities,
    create_open_operation,
    create_retrieval_operation,
)
from integrations.isaac_sim.bridge_server import BridgeHTTPServer, TaskStore

ISAAC_PYTHON_ENV = "LODGE_REAL_ISAAC_PYTHON"
PHYSICS_SCENE_ENV = "LODGE_REAL_ISAAC_PHYSICS_SCENE"


def _execute(
    session: Session,
    *,
    operation,
    target,
    actor_id: uuid.UUID,
    physics_file_id: uuid.UUID,
    parameters: dict[str, str] | None = None,
):
    run = create_operation_run(
        session,
        operation_type=operation,
        target_entity=target,
        parameters={"physics_scene_file_id": str(physics_file_id), **(parameters or {})},
        actor_id=actor_id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    execute_operation_run(
        session,
        run=run,
        actor_id=actor_id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    session.commit()
    queued = dict(run.result or {})
    execute_resource_task(session, run_id=run.id)
    session.commit()
    session.refresh(run)
    assert run.status == "succeeded", run.error
    return run, run.result["resource_task"]["external_task"], queued


def _run_closed_container_retrieval(
    db_session: Session,
    project: Project,
    admin_user,
    monkeypatch,
    tmp_path: Path,
    *,
    transfer_profile: str,
) -> None:
    isaac_python = Path(os.path.abspath(os.environ[ISAAC_PYTHON_ENV]))
    physics_scene = Path(os.path.abspath(os.environ[PHYSICS_SCENE_ENV]))
    if not isaac_python.is_file() or not physics_scene.is_file():
        pytest.fail("real Isaac Python or residential physics scene is unavailable")

    _room, model = _ready_room_model(db_session, project)
    external_task_world_helpers.prepare_site_model_source(db_session, model)
    entities = create_contained_retrieval_entities(
        db_session,
        project=project,
        model=model,
        manipulator_profile=transfer_profile,
    )
    scene_size = physics_scene.stat().st_size
    scene_hash = sha256_file(physics_scene)
    with physics_scene.open("rb") as source:
        initial_scene = create_verified_stream_file_asset(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            created_by=admin_user.id,
            source=source,
            size_bytes=scene_size,
            content_hash=scene_hash,
            filename=physics_scene.name,
            content_type="model/vnd.usda",
        )
    open_operation = create_open_operation(
        db_session,
        project=project,
        actor_id=admin_user.id,
        model_id=model.id,
        entities=entities,
    )
    retrieval_operation = create_retrieval_operation(
        db_session,
        project=project,
        actor_id=admin_user.id,
        model_id=model.id,
        entities=entities,
        transfer_profile=transfer_profile,
    )

    integration_root = Path(__file__).resolve().parents[4] / "integrations" / "isaac_sim"
    token = "real-isaac-contained-retrieval-token-at-least-32-characters"
    max_stage_bytes = max(512 * 1024 * 1024, scene_size + 16 * 1024 * 1024)
    store = TaskStore(
        state_dir=tmp_path / "bridge",
        isaac_python=isaac_python,
        runners={
            "isaac.articulation.command.v1": integration_root / "articulation_command.py",
            "isaac.vacuum.transfer.v1": integration_root / "vacuum_transfer.py",
            "isaac.franka.bound_transfer.v1": integration_root / "franka_bound_transfer.py",
        },
        max_input_bytes=max_stage_bytes,
        max_output_bytes=max_stage_bytes,
        startup_timeout_seconds=45,
    )
    server = BridgeHTTPServer(("127.0.0.1", 0), store=store, token=token)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setattr(
        settings,
        "external_task_endpoints",
        {
            "real-isaac-contained": ExternalTaskEndpoint(
                url=f"http://127.0.0.1:{server.server_address[1]}",
                token=token,
                max_input_bytes=max_stage_bytes,
                max_output_bytes=max_stage_bytes,
            )
        },
    )
    monkeypatch.setattr(
        "backend.modules.ontology.operations.worker_dispatch.schedule_operation_worker",
        lambda *_args, **_kwargs: None,
    )

    try:
        open_run, open_result, open_queued = _execute(
            db_session,
            operation=open_operation,
            target=entities["refrigerator"],
            actor_id=admin_user.id,
            physics_file_id=initial_scene.id,
        )
        open_controller = open_result["result"]
        cup_id = str(entities["cup"].id)
        assert cup_id not in open_controller["visibility_before"]["observed_entity_ids"]
        assert cup_id in open_controller["visibility_after"]["observed_entity_ids"]
        observed_after = open_controller["visibility_after"]["observed_entity_ids_by_observer"]
        assert all(cup_id in entity_ids for entity_ids in observed_after.values())
        assert len(observed_after) == 2
        assert open_controller["body_motion"]["rotation_degrees"] >= 30.0
        assert current_state_for_entity(db_session, entities["refrigerator"]) == "open"
        assert current_state_for_entity(db_session, entities["tool"]) == "available"
        assert open_queued["role_reservations"]["opener"][0]["status"] == "reserved"
        open_requirement = open_result["observation_requirements"][0]
        assert open_requirement["satisfied"] is True
        assert open_requirement["entities"][0]["distinct_observer_entity_ids"] == sorted(
            [
                str(entities["observer_primary"].id),
                str(entities["observer_secondary"].id),
            ]
        )
        assert len(open_result["output_artifacts"]) == 1
        continued_output = open_result["output_artifacts"][0]
        assert continued_output["name"] == "continued_scene.usda"
        continued_scene = db_session.get(FileAsset, uuid.UUID(continued_output["file_id"]))
        assert continued_scene is not None
        assert continued_scene.content_hash == continued_output["sha256"]
        stale_snapshot = db_session.get(
            SpatialWorldSnapshot,
            uuid.UUID(open_result["world_snapshot_id"]),
        )
        assert stale_snapshot is not None and verify_spatial_world_snapshot(stale_snapshot)
        stale_cup_position = _snapshot_position(stale_snapshot, entities["cup"].id)

        retrieval_run, retrieval_result, retrieval_queued = _execute(
            db_session,
            operation=retrieval_operation,
            target=entities["tool"],
            actor_id=admin_user.id,
            physics_file_id=continued_scene.id,
            parameters={
                "payload_entity_id": str(entities["cup"].id),
                "container_entity_id": str(entities["refrigerator"].id),
            },
        )
        corrected_snapshot = db_session.get(
            SpatialWorldSnapshot,
            uuid.UUID(retrieval_result["world_snapshot_id"]),
        )
        assert corrected_snapshot is not None and verify_spatial_world_snapshot(corrected_snapshot)
        assert corrected_snapshot.content_hash != stale_snapshot.content_hash
        corrected_cup_position = _snapshot_position(corrected_snapshot, entities["cup"].id)
        assert math.dist(corrected_cup_position, stale_cup_position) >= 0.05
        assert any(
            relationship["relationship_type"] == "contained_by"
            and relationship["from_entity_id"] == cup_id
            and relationship["to_entity_id"] == str(entities["refrigerator"].id)
            for relationship in corrected_snapshot.snapshot["relationships"]
        )
        retrieval_task = store.get(str(retrieval_run.id))
        request = retrieval_task.request
        assert request["world_snapshot"]["id"] == str(corrected_snapshot.id)
        assert request["roles"]["payload"][0]["position_m"] == pytest.approx(corrected_cup_position)
        physics_input = next(
            item for item in request["input_artifacts"] if item["name"] == "physics_scene.usda"
        )
        assert physics_input["file_id"] == str(continued_scene.id)
        assert physics_input["sha256"] == continued_scene.content_hash
        controller = retrieval_result["result"]
        expected_controller = (
            "KinematicVacuumContactTransfer"
            if transfer_profile == "vacuum"
            else "FrankaBoundTransfer"
        )
        actor_role = "vacuum_tool" if transfer_profile == "vacuum" else "manipulator"
        assert controller["controller"] == expected_controller
        assert controller["payload_entity_id"] == cup_id
        delivery_tolerance = 0.08 if transfer_profile == "vacuum" else 0.1
        assert controller["final_delivery_error_m"] <= delivery_tolerance
        if transfer_profile == "vacuum":
            assert controller["approach_raycast_hit"].startswith("/World/Entities/fridge_cup/")
        else:
            assert controller["payload_contact_reports"] > 0
            assert controller["forbidden_contact_reports"] == 0
            assert controller["spatial_outcome_artifact"] == "spatial-outcome.json"
            outcome = retrieval_result["spatial_outcome"]
            assert outcome["schema"] == "lodge.spatial-outcome.v2"
            assert {item["entity_id"] for item in outcome["trajectories"]} == {
                str(entities["tool"].id),
                str(entities["cup"].id),
            }
            assert outcome["contacts"]
            contact_kinds = {contact["kind"] for contact in outcome["contacts"]}
            assert "grasp" in contact_kinds
            assert contact_kinds <= {"grasp", "proximity"}
            assert retrieval_result["result_metric_evaluation"]["status"] == "passed"
            assert {
                metric["name"]: metric["value"]
                for metric in retrieval_result["result_metric_evaluation"]["metrics"]
            } == pytest.approx(
                {
                    "goal_error_m": controller["final_delivery_error_m"],
                    "duration_seconds": controller["steps"] / 60.0,
                    "forbidden_contact_count": controller["forbidden_contact_reports"],
                }
            )
            assert max(controller["reachability"].values()) <= 0.85
            motion_planning = controller["motion_planning"]
            assert motion_planning["planner"] == "cuMotionGraphBasedMotionPlanner"
            assert motion_planning["control_frame"] == "panda_hand"
            assert motion_planning["minimum_environment_clearance_m"] == 0.02
            assert motion_planning["collision_model_uncertainty_m"] == 0.01
            assert motion_planning["planning_environment_clearance_m"] == 0.03
            insertion_count = request["parameters"]["insertion_waypoint_count"]
            delivery_count = request["parameters"]["delivery_waypoint_count"]
            assert [phase["phase"] for phase in motion_planning["phases"]] == [
                "move_to_retreat_staging",
                "move_to_orientation_staging",
                "orient_at_staging",
                "stage_exterior_clearance",
                "move_to_pregrasp",
                *[
                    f"advance_to_grasp_entry_{index}_of_{insertion_count}"
                    for index in range(1, insertion_count)
                ],
                "insert_to_grasp_entry",
                "align_to_grasp",
                "move_to_post_grasp",
                "withdraw_from_source",
                "move_to_transfer_clearance",
                "move_to_delivery_clearance",
                *[
                    f"advance_to_delivery_{index}_of_{delivery_count}"
                    for index in range(1, delivery_count)
                ],
                "move_to_delivery",
                "retreat_from_destination",
            ]
            assert all(
                phase["waypoint_count"] > 0
                and phase["duration_seconds"] > 0.0
                and phase["controlled_joint_names"]
                for phase in motion_planning["phases"]
            )
        assert retrieval_queued["role_reservations"][actor_role][0]["status"] == "reserved"
        assert current_state_for_entity(db_session, entities["tool"]) == "available"
        assert retrieval_result["observation_requirements"][0]["satisfied"] is True
        assert len(retrieval_result["output_artifacts"]) == (
            1 if transfer_profile == "vacuum" else 2
        )
        assert (
            db_session.exec(
                select(EntityRelationship).where(
                    EntityRelationship.from_entity_id == entities["cup"].id,
                    EntityRelationship.to_entity_id == entities["refrigerator"].id,
                    EntityRelationship.relationship_type == "contained_by",
                )
            ).first()
            is None
        )

        if result_path := os.environ.get("LODGE_REAL_ISAAC_RESULT_PATH"):
            open_task = store.get(str(open_run.id))
            Path(result_path).write_text(
                json.dumps(
                    {
                        "code_revision": os.environ.get("LODGE_REAL_ISAAC_CODE_REVISION"),
                        "corrected_snapshot_hash": corrected_snapshot.content_hash,
                        "corrected_snapshot_id": str(corrected_snapshot.id),
                        "continued_scene_sha256": continued_scene.content_hash,
                        "final_delivery_error_m": controller["final_delivery_error_m"],
                        "initial_scene_sha256": initial_scene.content_hash,
                        "open_event_stream_sha256": sha256_file(open_task.events_path),
                        "open_operation_run_id": str(open_run.id),
                        "open_request_sha256": sha256_file(open_task.directory / "request.json"),
                        "post_open_visibility": open_controller["visibility_after"],
                        "pre_open_visibility": open_controller["visibility_before"],
                        "retrieval_event_stream_sha256": sha256_file(retrieval_task.events_path),
                        "retrieval_operation_run_id": str(retrieval_run.id),
                        "retrieval_request_sha256": sha256_file(
                            retrieval_task.directory / "request.json"
                        ),
                        "stale_snapshot_hash": stale_snapshot.content_hash,
                        "stale_snapshot_id": str(stale_snapshot.id),
                        "status": "passed",
                        "transfer_profile": transfer_profile,
                        "transfer_result": controller,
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


@pytest.mark.skipif(
    not os.environ.get(ISAAC_PYTHON_ENV) or not os.environ.get(PHYSICS_SCENE_ENV),
    reason=f"real contained retrieval gate requires {ISAAC_PYTHON_ENV} and {PHYSICS_SCENE_ENV}",
)
def test_closed_container_is_opened_sensed_and_retrieved_in_a_fresh_process(
    db_session: Session,
    project: Project,
    admin_user,
    monkeypatch,
    tmp_path: Path,
) -> None:
    _run_closed_container_retrieval(
        db_session,
        project,
        admin_user,
        monkeypatch,
        tmp_path,
        transfer_profile="vacuum",
    )


@pytest.mark.skipif(
    not os.environ.get(ISAAC_PYTHON_ENV) or not os.environ.get(PHYSICS_SCENE_ENV),
    reason=f"real contained retrieval gate requires {ISAAC_PYTHON_ENV} and {PHYSICS_SCENE_ENV}",
)
def test_closed_container_is_retrieved_by_articulated_franka(
    db_session: Session,
    project: Project,
    admin_user,
    monkeypatch,
    tmp_path: Path,
) -> None:
    _run_closed_container_retrieval(
        db_session,
        project,
        admin_user,
        monkeypatch,
        tmp_path,
        transfer_profile="franka",
    )
