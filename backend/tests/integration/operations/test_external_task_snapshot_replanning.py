from __future__ import annotations

import json
import sys
import threading
import uuid
from pathlib import Path

import pytest
from sqlmodel import Session

from backend.config import settings
from backend.config.external_tasks import ExternalTaskEndpoint
from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.ontology.registry.core import create_entity
from backend.models.knowledge.site_models import SpatialWorldSnapshot
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.operations import create_operation_run, create_operation_type
from backend.modules.ontology.operations.resource_task_external import execute_external_task
from backend.modules.ontology.projection.contract import (
    complete_projection_run,
    start_projection_run,
)
from backend.modules.ontology.spatial.placements import place_entity
from backend.modules.ontology.spatial.snapshot_integrity import (
    serialize_spatial_world_snapshot,
    verify_spatial_world_snapshot,
)
from backend.tests.support import external_task_world_helpers
from backend.tests.support.alert_seed_helpers import operational_facility_type
from backend.tests.integration.network.test_spatial_placements import _ready_room_model
from integrations.isaac_sim.bridge_server import BridgeHTTPServer, TaskStore


def _snapshot_position(snapshot: SpatialWorldSnapshot, entity_id: uuid.UUID) -> list[float]:
    entity = next(row for row in snapshot.snapshot["entities"] if row["id"] == str(entity_id))
    return entity["frame"]["position_m"]


def test_external_task_observations_stage_a_new_corrected_snapshot(
    db_session: Session,
    project: Project,
    admin_user,
    monkeypatch,
    tmp_path: Path,
) -> None:
    room, model = _ready_room_model(db_session, project)
    source_bytes = external_task_world_helpers.prepare_site_model_source(db_session, model)
    operational_facility_type(db_session, project, name="mobile_robot")
    setup_run, setup_envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=uuid.uuid4(),
        trigger_kind="test",
        projector_id="external_task_replanning_fixture",
        write_scope="test:external_task_replanning",
    )
    robot = create_entity(
        db_session,
        project.id,
        "mobile_robot",
        "Inspection robot",
        projection_envelope=setup_envelope,
    )
    item = create_entity(
        db_session,
        project.id,
        "object",
        "Tracked workpiece",
        projection_envelope=setup_envelope,
    )
    destination = create_entity(
        db_session,
        project.id,
        "surface",
        "Assembly surface",
        projection_envelope=setup_envelope,
    )
    for entity, position, dimensions in (
        (robot, (0.0, 0.0, 0.0), (0.6, 0.6, 0.9)),
        (item, (0.4, 0.2, 0.03), (0.05, 0.05, 0.05)),
        (destination, (-0.3, 0.2, 0.04), (0.3, 0.3, 0.04)),
    ):
        place_entity(
            db_session,
            model=model,
            entity=entity,
            x_m=position[0],
            y_m=position[1],
            z_m=position[2],
            observed_at=None,
            projection_envelope=setup_envelope,
            dimensions_m=dimensions,
        )
    complete_projection_run(db_session, setup_run)

    operation = create_operation_type(
        db_session,
        project=project,
        name="sensor_corrected_external_task",
        display_name="Sensor-corrected external task",
        target_entity_type="mobile_robot",
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="resource_task",
        adapter_config={
            "roles": [
                {"name": "manipulator", "entity_refs": ["target"]},
                {"name": "payload", "entity_refs": [f"entity:{item.id}"]},
                {"name": "destination", "entity_refs": [f"entity:{destination.id}"]},
            ],
            "driver": "external_task",
            "endpoint_id": "test-worker",
            "task_type": "test.pose-transfer.v1",
            "site_model_id": str(model.id),
            "world_snapshot_parameter": "comparison_snapshot_id",
            "task_timeout_seconds": 10,
            "poll_interval_seconds": 0.1,
        },
        actor_id=admin_user.id,
    )
    roles = {
        "manipulator": (robot,),
        "payload": (item,),
        "destination": (destination,),
    }
    runner = Path(__file__).resolve().parents[2] / "fixtures" / "fake_isaac_executor.py"
    token = "test-external-token-that-is-at-least-32-characters"
    store = TaskStore(
        state_dir=tmp_path / "bridge",
        isaac_python=Path(sys.executable),
        runners={"test.pose-transfer.v1": runner},
    )
    server = BridgeHTTPServer(("127.0.0.1", 0), store=store, token=token)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setattr(
        settings,
        "external_task_endpoints",
        {
            "test-worker": ExternalTaskEndpoint(
                url=f"http://127.0.0.1:{server.server_address[1]}",
                token=token,
            )
        },
    )
    config = dict(operation.adapter_config)

    try:
        first_run = create_operation_run(
            db_session,
            operation_type=operation,
            target_entity=robot,
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )
        first_result = execute_external_task(
            db_session,
            run=first_run,
            roles=roles,
            config=config,
        )
        first_run.status = "succeeded"
        first_run.result = {"resource_task": {"external_task": first_result}}
        db_session.add(first_run)
        db_session.commit()
        first_snapshot = db_session.get(
            SpatialWorldSnapshot,
            uuid.UUID(first_result["world_snapshot_id"]),
        )
        assert first_snapshot is not None
        first_bytes = serialize_spatial_world_snapshot(first_snapshot.snapshot)
        assert _snapshot_position(first_snapshot, item.id) == pytest.approx([0.4, 0.2, 0.03])

        second_run = create_operation_run(
            db_session,
            operation_type=operation,
            target_entity=robot,
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )
        second_result = execute_external_task(
            db_session,
            run=second_run,
            roles=roles,
            config=config,
        )
        second_snapshot = db_session.get(
            SpatialWorldSnapshot,
            uuid.UUID(second_result["world_snapshot_id"]),
        )
        assert second_snapshot is not None

        corrected_position = [0.4, -0.2, 0.12]
        assert verify_spatial_world_snapshot(first_snapshot)
        assert verify_spatial_world_snapshot(second_snapshot)
        assert first_snapshot.id != second_snapshot.id
        assert first_snapshot.content_hash != second_snapshot.content_hash
        assert serialize_spatial_world_snapshot(first_snapshot.snapshot) == first_bytes
        assert _snapshot_position(first_snapshot, item.id) == pytest.approx([0.4, 0.2, 0.03])
        assert _snapshot_position(second_snapshot, item.id) == pytest.approx(corrected_position)

        submitted = store.get(str(second_run.id)).request
        assert submitted["world_snapshot"] == {
            "id": str(second_snapshot.id),
            "content_hash": second_snapshot.content_hash,
            "captured_at": second_snapshot.snapshot["captured_at"],
            "site_model_id": str(model.id),
        }
        assert submitted["roles"]["payload"][0]["position_m"] == pytest.approx(corrected_position)
        staged_bytes = (
            store.get(str(second_run.id)).directory / "inputs" / "world_snapshot.json"
        ).read_bytes()
        assert staged_bytes == serialize_spatial_world_snapshot(second_snapshot.snapshot)
        staged = json.loads(staged_bytes)
        staged_item = next(row for row in staged["entities"] if row["id"] == str(item.id))
        assert staged_item["frame"]["position_m"] == pytest.approx(corrected_position)
        external_task_world_helpers.assert_staged_world_assets(
            store,
            run_id=second_run.id,
            snapshot=second_snapshot,
            source_bytes=source_bytes,
        )
        second_run.status = "succeeded"
        second_run.result = {"resource_task": {"external_task": second_result}}
        db_session.add(second_run)
        db_session.commit()

        pinned_run = create_operation_run(
            db_session,
            operation_type=operation,
            target_entity=robot,
            parameters={"comparison_snapshot_id": str(first_snapshot.id)},
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )
        pinned_result = execute_external_task(
            db_session,
            run=pinned_run,
            roles=roles,
            config=config,
        )
        assert pinned_result["world_snapshot_id"] == str(first_snapshot.id)
        assert pinned_result["world_snapshot_hash"] == first_snapshot.content_hash
        pinned_request = store.get(str(pinned_run.id)).request
        assert pinned_request["world_snapshot"]["id"] == str(first_snapshot.id)
        assert pinned_request["roles"]["payload"][0]["position_m"] == pytest.approx(
            [0.4, 0.2, 0.03]
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
