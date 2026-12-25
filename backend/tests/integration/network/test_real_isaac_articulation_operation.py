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
from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.files import create_verified_stream_file_asset
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.site_models import SpatialFrameTransform
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.operations import (
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)
from backend.modules.ontology.operations.object_state import current_state_for_entity
from backend.modules.ontology.operations.resource_task import execute_resource_task
from backend.modules.ontology.projection.contract import (
    complete_projection_run,
    projection_column_values,
    start_projection_run,
)
from backend.modules.ontology.spatial.placements import place_entity
from backend.tests.support import external_task_world_helpers
from backend.tests.support.alert_seed_helpers import operational_facility_type
from backend.tests.integration.network.test_spatial_placements import _ready_room_model
from backend.tests.support.isaac_active_perception_tasking_helpers import sha256_file
from integrations.isaac_sim.bridge_server import BridgeHTTPServer, TaskStore
from integrations.isaac_sim.residential_scene_spec import ENTITY_SPECS

ISAAC_PYTHON_ENV = "LODGE_REAL_ISAAC_PYTHON"
PHYSICS_SCENE_ENV = "LODGE_REAL_ISAAC_PHYSICS_SCENE"
REFRIGERATOR = next(spec for spec in ENTITY_SPECS if spec.key == "refrigerator")


@pytest.mark.skipif(
    not os.environ.get(ISAAC_PYTHON_ENV) or not os.environ.get(PHYSICS_SCENE_ENV),
    reason=f"real articulation gate requires {ISAAC_PYTHON_ENV} and {PHYSICS_SCENE_ENV}",
)
def test_operation_drives_bound_real_articulation_without_moving_parent_pose(
    db_session: Session,
    project: Project,
    admin_user,
    monkeypatch,
    tmp_path: Path,
) -> None:
    isaac_python = Path(os.path.abspath(os.environ[ISAAC_PYTHON_ENV]))
    physics_scene = Path(os.path.abspath(os.environ[PHYSICS_SCENE_ENV]))
    if not isaac_python.is_file() or not physics_scene.is_file():
        pytest.fail("real Isaac Python or residential physics scene is unavailable")

    _room, model = _ready_room_model(db_session, project)
    external_task_world_helpers.prepare_site_model_source(db_session, model)
    appliance_type = operational_facility_type(db_session, project, name="appliance")
    appliance_type.operational_config = {
        "enabled": True,
        "initial_state": "closed",
        "states": [
            {"name": "closed", "display_name": "Closed"},
            {"name": "opening", "display_name": "Opening"},
            {"name": "open", "display_name": "Open"},
        ],
    }
    db_session.add(appliance_type)
    setup_run, envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=uuid.uuid4(),
        trigger_kind="test",
        projector_id="real_isaac_articulation_fixture",
        write_scope="test:real_isaac_articulation",
    )
    refrigerator = Entity(
        id=uuid.UUID(REFRIGERATOR.entity_id),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="appliance",
        canonical_name="Residential articulated appliance",
        aliases=["Residential articulated appliance"],
        properties={"physical_capabilities": ["articulate"]},
        **projection_column_values(envelope),
    )
    db_session.add(refrigerator)
    db_session.flush()
    place_entity(
        db_session,
        model=model,
        entity=refrigerator,
        x_m=REFRIGERATOR.position_m[0],
        y_m=REFRIGERATOR.position_m[1],
        z_m=REFRIGERATOR.position_m[2],
        observed_at=None,
        projection_envelope=envelope,
        dimensions_m=[0.736, 0.907, 1.73],
    )
    complete_projection_run(db_session, setup_run)
    initial_placement = db_session.exec(
        select(SpatialFrameTransform)
        .where(SpatialFrameTransform.site_model_id == model.id)
        .where(SpatialFrameTransform.child_entity_id == refrigerator.id)
        .where(col(SpatialFrameTransform.observed_at).is_(None))
    ).one()
    initial_position = [initial_placement.x_m, initial_placement.y_m, initial_placement.z_m]
    physics_scene_size = physics_scene.stat().st_size
    physics_scene_hash = sha256_file(physics_scene)
    with physics_scene.open("rb") as source:
        physics_file = create_verified_stream_file_asset(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            created_by=admin_user.id,
            source=source,
            size_bytes=physics_scene_size,
            content_hash=physics_scene_hash,
            filename=physics_scene.name,
            content_type="model/vnd.usda",
        )
    operation = create_operation_type(
        db_session,
        project=project,
        name="open_articulation",
        display_name="Open articulation",
        target_entity_type="appliance",
        allowed_source_states=["closed"],
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        parameter_schema={
            "type": "object",
            "required": ["physics_scene_file_id"],
            "properties": {"physics_scene_file_id": {"type": "string", "format": "uuid"}},
        },
        execution_adapter="resource_task",
        adapter_config={
            "roles": [{"name": "articulation", "entity_refs": ["target"]}],
            "driver": "external_task",
            "endpoint_id": "real-isaac-articulation",
            "task_type": "isaac.articulation.command.v1",
            "site_model_id": str(model.id),
            "task_timeout_seconds": 900,
            "poll_interval_seconds": 0.5,
            "target_executing_state": "opening",
            "target_succeeded_state": "open",
            "target_failed_state": "closed",
            "target_cancelled_state": "closed",
            "task_parameters": {
                "joint_type": "PhysicsRevoluteJoint",
                "joint_axis": "Z",
                "joint_ordinal": 1,
                "target_position": -90.0,
                "drive_stiffness": 10_000.0,
                "drive_damping": 1_000.0,
                "drive_max_force": 1_000.0,
                "settle_frames": 300,
            },
            "input_artifacts": [
                {
                    "name": "physics_scene.usda",
                    "parameter": "physics_scene_file_id",
                    "content_types": ["model/vnd.usda"],
                }
            ],
        },
        actor_id=admin_user.id,
    )

    runner = (
        Path(__file__).resolve().parents[4]
        / "integrations"
        / "isaac_sim"
        / "articulation_command.py"
    )
    token = "real-isaac-articulation-token-at-least-32-characters"
    max_input_bytes = max(
        512 * 1024 * 1024,
        physics_scene_size + 1024**2,
    )
    store = TaskStore(
        state_dir=tmp_path / "bridge",
        isaac_python=isaac_python,
        runners={"isaac.articulation.command.v1": runner},
        max_input_bytes=max_input_bytes,
    )
    server = BridgeHTTPServer(("127.0.0.1", 0), store=store, token=token)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setattr(
        settings,
        "external_task_endpoints",
        {
            "real-isaac-articulation": ExternalTaskEndpoint(
                url=f"http://127.0.0.1:{server.server_address[1]}",
                token=token,
                max_input_bytes=max_input_bytes,
            )
        },
    )
    monkeypatch.setattr(
        "backend.modules.ontology.operations.worker_dispatch.schedule_operation_worker",
        lambda *_args, **_kwargs: None,
    )
    try:
        run = create_operation_run(
            db_session,
            operation_type=operation,
            target_entity=refrigerator,
            parameters={"physics_scene_file_id": str(physics_file.id)},
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )
        execute_operation_run(
            db_session,
            run=run,
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )
        db_session.commit()
        queued = dict(run.result or {})
        execute_resource_task(db_session, run_id=run.id)
        db_session.commit()
        db_session.refresh(run)

        assert run.status == "succeeded", run.error
        assert queued["roles"] == {"articulation": [str(refrigerator.id)]}
        assert current_state_for_entity(db_session, refrigerator) == "open"
        result = run.result["resource_task"]["external_task"]
        controller = result["result"]
        assert controller["entity_id"] == str(refrigerator.id)
        assert controller["body_motion"]["rotation_degrees"] >= 30.0
        assert len(controller["body_trajectory"]) >= 3
        task = store.get(str(run.id))
        assert task.observations == []
        request = task.request
        assert request["roles"]["articulation"][0]["entity_id"] == str(refrigerator.id)
        physics_input = next(
            item for item in request["input_artifacts"] if item["name"] == "physics_scene.usda"
        )
        assert physics_input["file_id"] == str(physics_file.id)
        assert physics_input["sha256"] == physics_file.content_hash
        current_snapshot = result["world_snapshot_id"]
        assert current_snapshot == request["world_snapshot"]["id"]
        refreshed_placement = db_session.exec(
            select(SpatialFrameTransform)
            .where(SpatialFrameTransform.site_model_id == model.id)
            .where(SpatialFrameTransform.child_entity_id == refrigerator.id)
            .where(col(SpatialFrameTransform.observed_at).is_(None))
        ).one()
        assert [
            refreshed_placement.x_m,
            refreshed_placement.y_m,
            refreshed_placement.z_m,
        ] == pytest.approx(initial_position)
        if result_path := os.environ.get("LODGE_REAL_ISAAC_RESULT_PATH"):
            Path(result_path).write_text(
                json.dumps(
                    {
                        "body_motion": controller["body_motion"],
                        "body_trajectory_samples": len(controller["body_trajectory"]),
                        "code_revision": os.environ.get("LODGE_REAL_ISAAC_CODE_REVISION"),
                        "entity_id": str(refrigerator.id),
                        "event_stream_sha256": sha256_file(task.events_path),
                        "operation_run_id": str(run.id),
                        "physics_scene_sha256": physics_file.content_hash,
                        "request_sha256": sha256_file(task.directory / "request.json"),
                        "resulting_state": current_state_for_entity(db_session, refrigerator),
                        "spatial_observation_count": len(task.observations),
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
