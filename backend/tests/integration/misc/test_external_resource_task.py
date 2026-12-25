from __future__ import annotations

import json
import os
import sys
import threading
import uuid
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from sqlmodel import Session, col, select

from backend.config import settings
from backend.config.external_tasks import ExternalTaskEndpoint
from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.ontology_operation_control_tool import ControlOntologyOperationTool
from backend.core.agent.ontology_operation_tools import ProposeOntologyOperationTool
from backend.core.agent.ontology_workspace import QueryOntologyWorkspaceTool
from backend.core.auth.base import AuthUser
from backend.core.files import create_file_asset
from backend.core.ontology.registry.core import create_entity
from backend.models.communications.conversations import Conversation
from backend.models.events.domain_events import DomainEvent
from backend.models.events.operational_map_events import OperationalMapEvent
from backend.models.file_asset import FileAsset
from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.ontology_operations import (
    OntologyObjectState,
    OntologyOperationRun,
)
from backend.models.knowledge.site_models import (
    SiteModelVersion,
    SpatialFrameTransform,
    SpatialObservationEvidence,
    SpatialWorldSnapshot,
)
from backend.models.knowledge.spatial_coverage import SpatialCoverageEvidence
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.object_storage import get_object_storage
from backend.modules.ontology.operations import create_operation_type
from backend.modules.ontology.operations.resource_task import execute_resource_task
from backend.modules.ontology.projection.contract import (
    complete_projection_run,
    projection_column_values,
    start_projection_run,
)
from backend.modules.ontology.spatial.coverage_evidence import (
    SpatialCoverageInput,
    persist_spatial_coverage_evidence,
)
from backend.modules.ontology.spatial.observation_evidence import (
    SpatialEvidenceInput,
    persist_spatial_evidence,
)
from backend.modules.ontology.spatial.placements import place_entity
from backend.modules.ontology.spatial.snapshot_integrity import serialize_spatial_world_snapshot
from backend.tests.integration.network.test_spatial_placements import _ready_room_model
from backend.tests.support import external_task_world_helpers
from backend.tests.support.alert_seed_helpers import operational_facility_type
from integrations.isaac_sim.bridge_server import BridgeHTTPServer, TaskStore


@pytest.mark.usefixtures("acting_admin")
@pytest.mark.parametrize(
    ("invalid_reconstruction", "missing_required_evidence"),
    [(False, False), (True, False), (False, True)],
)
def test_external_resource_task_round_trips_through_authenticated_endpoint(
    db_session: Session,
    project: Project,
    admin_user,
    session_factory,
    monkeypatch,
    tmp_path: Path,
    invalid_reconstruction: bool,
    missing_required_evidence: bool,
) -> None:
    room, model = _ready_room_model(db_session, project)
    source_bytes = external_task_world_helpers.prepare_site_model_source(db_session, model)
    robot_type = operational_facility_type(db_session, project, name="mobile_robot")
    robot_type.operational_config = {
        "enabled": True,
        "initial_state": "available",
        "states": [
            {"name": "available", "display_name": "Available"},
            {"name": "delivering", "display_name": "Delivering"},
            {"name": "failed", "display_name": "Failed", "terminal": True},
            {"name": "cancelled", "display_name": "Cancelled", "terminal": True},
        ],
    }
    db_session.add(robot_type)
    projection_run, envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=uuid.uuid4(),
        trigger_kind="test",
        projector_id="test_external_task",
        write_scope="test:external_task",
    )
    robot = create_entity(
        db_session,
        project.id,
        "mobile_robot",
        "Franka robot",
        properties={"availability": "available", "capabilities": ["pick", "place"]},
        projection_envelope=envelope,
    )
    item = create_entity(
        db_session,
        project.id,
        "drink",
        "Water bottle",
        projection_envelope=envelope,
    )
    destination = create_entity(
        db_session,
        project.id,
        "furniture",
        "Serving tray",
        projection_envelope=envelope,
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
            projection_envelope=envelope,
            dimensions_m=dimensions,
        )
    for relationship_type, endpoint in (
        ("assigned_item", item),
        ("delivery_destination", destination),
    ):
        db_session.add(
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=robot.id,
                to_entity_id=endpoint.id,
                relationship_type=relationship_type,
                **projection_column_values(envelope),
            )
        )
    complete_projection_run(db_session, projection_run)

    observation_bytes = b"complete calibrated observation bundle"
    observation_file = create_file_asset(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        created_by=admin_user.id,
        data=observation_bytes,
        filename="observations.zip",
        content_type="application/zip",
    )

    real_bridge_url = os.environ.get("LODGE_REAL_ISAAC_BRIDGE_URL")
    real_bridge_token = os.environ.get("LODGE_REAL_ISAAC_BRIDGE_TOKEN")
    real_runtime = bool(real_bridge_url or real_bridge_token)
    if real_runtime and not (real_bridge_url and real_bridge_token):
        raise AssertionError("real Isaac validation requires both bridge URL and token")
    if real_runtime and (invalid_reconstruction or missing_required_evidence):
        pytest.skip("negative external-task paths are exercised by the typed fixture")
    token = real_bridge_token or "test-external-token-that-is-at-least-32-characters"
    store: TaskStore | None = None
    server: BridgeHTTPServer | None = None
    thread: threading.Thread | None = None
    if real_runtime:
        bridge_url = str(real_bridge_url)
    else:
        runner = Path(__file__).resolve().parents[2] / "fixtures" / "fake_isaac_executor.py"
        store = TaskStore(
            state_dir=tmp_path / "bridge",
            isaac_python=Path(sys.executable),
            runners={"test.pose-transfer.v1": runner},
        )
        server = BridgeHTTPServer(("127.0.0.1", 0), store=store, token=token)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        bridge_url = f"http://127.0.0.1:{server.server_address[1]}"
    monkeypatch.setattr(
        settings,
        "external_task_endpoints",
        {
            "test-worker": ExternalTaskEndpoint(
                url=bridge_url,
                token=token,
            )
        },
    )
    monkeypatch.setattr(
        "backend.modules.ontology.operations.worker_dispatch.schedule_operation_worker",
        lambda *_args, **_kwargs: None,
    )
    try:
        assert httpx.post(f"{bridge_url}/v1/tasks", json={}).status_code == 401
        operation = create_operation_type(
            db_session,
            project=project,
            name="external_pose_transfer",
            display_name="External pose transfer",
            target_entity_type="mobile_robot",
            allowed_source_states=["available"],
            approval_policy={"requires_approval": False, "allow_auto_execute": True},
            parameter_schema={
                "type": "object",
                "required": ["observation_file_id"],
                "properties": {"observation_file_id": {"type": "string", "format": "uuid"}},
            },
            execution_adapter="resource_task",
            adapter_config={
                "roles": [
                    {"name": "manipulator", "entity_refs": ["target"]},
                    {"name": "payload", "entity_refs": ["linked:assigned_item"]},
                    {
                        "name": "destination",
                        "entity_refs": ["linked:delivery_destination"],
                    },
                ],
                "driver": "external_task",
                "endpoint_id": "test-worker",
                "task_type": (
                    "isaac.franka.pick_place.v1" if real_runtime else "test.pose-transfer.v1"
                ),
                "site_model_id": str(model.id),
                "task_timeout_seconds": 120 if real_runtime else 10,
                "poll_interval_seconds": 0.1,
                "task_parameters": {
                    "place_offset_m": [0.0, 0.0, 0.08],
                    "invalid_reconstruction_entity_id": invalid_reconstruction,
                    "suppress_observations": missing_required_evidence,
                },
                "input_artifacts": [
                    {
                        "name": "observations.zip",
                        "parameter": "observation_file_id",
                        "content_types": ["application/zip"],
                    }
                ],
                **(
                    {
                        "observation_requirements": [
                            {
                                "observed_role": "payload",
                                "minimum_observations_per_entity": 1,
                            }
                        ]
                    }
                    if not real_runtime
                    else {}
                ),
                **(
                    {
                        "result_projection": {
                            "kind": "spatial_reconstruction",
                            "artifact": "reconstruction.json",
                        }
                    }
                    if not real_runtime
                    else {}
                ),
                "target_executing_state": "delivering",
                "target_succeeded_state": "available",
                "target_failed_state": "failed",
                "target_cancelled_state": "cancelled",
            },
            actor_id=admin_user.id,
        )
        discovery = QueryOntologyWorkspaceTool(
            session_factory,
            project.id,
            user_id=admin_user.id,
            auth_user=AuthUser(
                user_id=str(admin_user.id),
                email=admin_user.email,
                display_name=admin_user.display_name or admin_user.email,
                is_admin=admin_user.is_admin,
                tenant_id=admin_user.tenant_id,
            ),
        )._execute_sync(
            {
                "action": "list_operation_types",
                "target_entity_type": "mobile_robot",
            }
        )
        discovered = {row["name"]: row for row in discovery["rows"]}
        assert discovered[operation.name]["execution_adapter"] == "resource_task"
        assert discovered[operation.name]["adapter_config"]["driver"] == "external_task"
        conversation = Conversation(
            tenant_id=project.tenant_id,
            project_id=project.id,
            user_id=admin_user.id,
            title="External task agent invocation",
        )
        db_session.add(conversation)
        db_session.commit()
        db_session.refresh(conversation)
        context = AgentInvocationContext(
            conversation_id=conversation.id,
            model_id="test-codex-model",
            tool_name="propose_ontology_operation",
            tool_call_id="proposal-call",
            turn_index=0,
            user_id=admin_user.id,
        )
        proposer = ProposeOntologyOperationTool(
            session_factory,
            project.id,
            user_id=admin_user.id,
        )
        proposer.set_invocation_context(context)
        proposed = proposer._execute_sync(
            {
                "operation_type_id": operation.name,
                "target_entity_id": str(robot.id),
                "parameters": {"observation_file_id": str(observation_file.id)},
                "source_refs": [{"kind": "entity", "id": str(robot.id)}],
                "rationale": "Reconstruct the observed environment from governed evidence.",
            }
        )
        assert proposed["ok"] is True, proposed
        run_id = uuid.UUID(proposed["operation_run"]["id"])
        controller = ControlOntologyOperationTool(
            session_factory,
            project.id,
            user_id=admin_user.id,
        )
        controller.set_invocation_context(
            AgentInvocationContext(
                conversation_id=conversation.id,
                model_id="test-codex-model",
                tool_name="control_ontology_operation",
                tool_call_id="execute-call",
                turn_index=0,
                user_id=admin_user.id,
            )
        )
        execution = controller._execute_sync({"action": "execute", "operation_run_id": str(run_id)})
        assert execution["ok"] is True, execution
        assert execution["operation_run"]["status"] == "executing"
        db_session.expire_all()
        run = db_session.get(OntologyOperationRun, run_id)
        assert run is not None
        execute_resource_task(db_session, run_id=run.id)
        db_session.commit()

        db_session.refresh(run)
        inspected = controller._execute_sync({"action": "inspect", "operation_run_id": str(run.id)})
        assert inspected["ok"] is True, inspected
        assert inspected["operation_run"]["status"] == run.status
        assert inspected["operation_run"]["progress_status"] in {"completed", "failed"}
        if invalid_reconstruction:
            assert run.status == "failed"
            assert "outside the task" in (run.error or "")
            revisions = db_session.exec(
                select(SiteModelVersion).where(SiteModelVersion.project_id == project.id)
            ).all()
            assert [revision.id for revision in revisions] == [model.id]
            files = db_session.exec(
                select(FileAsset).where(FileAsset.project_id == project.id)
            ).all()
            assert all(file.filename != "reconstruction.json" for file in files)
            return
        if missing_required_evidence:
            assert run.status == "failed"
            assert "without satisfying observation requirements" in (run.error or "")
            evidence = db_session.exec(
                select(SpatialObservationEvidence).where(
                    col(SpatialObservationEvidence.source_operation_run_id) == run.id
                )
            ).all()
            assert evidence == []
            coverage = db_session.exec(
                select(SpatialCoverageEvidence).where(
                    col(SpatialCoverageEvidence.source_operation_run_id) == run.id
                )
            ).all()
            assert coverage == []
            files = db_session.exec(
                select(FileAsset).where(FileAsset.project_id == project.id)
            ).all()
            assert all(file.filename != "reconstruction.json" for file in files)
            return
        state = db_session.exec(
            select(OntologyObjectState).where(OntologyObjectState.entity_id == robot.id)
        ).one()
        observations = list(
            db_session.exec(
                select(SpatialFrameTransform).where(
                    col(SpatialFrameTransform.projector_id) == "resource_task:external_task"
                )
            ).all()
        )
        evidence = list(
            db_session.exec(
                select(SpatialObservationEvidence).where(
                    col(SpatialObservationEvidence.source_operation_run_id) == run.id
                )
            ).all()
        )
        coverage = list(
            db_session.exec(
                select(SpatialCoverageEvidence).where(
                    col(SpatialCoverageEvidence.source_operation_run_id) == run.id
                )
            ).all()
        )
        coverage_events = list(
            db_session.exec(
                select(DomainEvent).where(
                    col(DomainEvent.verb) == "ontology.spatial.coverage_observed",
                    col(DomainEvent.asset_id) == run.id,
                )
            ).all()
        )
        result = run.result["resource_task"]["external_task"]
        snapshot = db_session.get(SpatialWorldSnapshot, uuid.UUID(result["world_snapshot_id"]))
        assert run.status == "succeeded", run.error
        if coverage:
            assert len(coverage_events) == 1
            assert coverage_events[0].payload == {
                "site_model_id": str(model.id),
                "observation_count": len(coverage),
            }
            invalidation = db_session.exec(
                select(OperationalMapEvent).where(
                    col(OperationalMapEvent.domain_event_id) == coverage_events[0].id
                )
            ).one()
            assert invalidation.topics == ["spatial"]
        else:
            assert coverage_events == []
        assert state.state == "available"
        assert result["execution_kind"] == "external_spatial_task"
        assert result["endpoint_id"] == "test-worker"
        if not real_runtime:
            assert result["observation_requirements"] == [
                {
                    "observed_role": "payload",
                    "observed_entity_ids": [str(item.id)],
                    "observer_role": None,
                    "observer_entity_ids": [],
                    "minimum_observations_per_entity": 1,
                    "minimum_distinct_observers": 0,
                    "allow_ambiguous_identity": False,
                    "entities": [
                        {
                            "entity_id": str(item.id),
                            "observation_count": 1,
                            "distinct_observer_entity_ids": [],
                            "satisfied": True,
                        }
                    ],
                    "satisfied": True,
                }
            ]
        assert snapshot is not None
        snapshot_input, world_assets_input, observation_input = result["input_artifacts"]
        assert snapshot_input == {
            "name": "world_snapshot.json",
            "path": "inputs/world_snapshot.json",
            "source_kind": "spatial_world_snapshot",
            "source_id": str(snapshot.id),
            "filename": "world_snapshot.json",
            "content_type": "application/vnd.lodge.spatial-world-snapshot+json",
            "size_bytes": len(serialize_spatial_world_snapshot(snapshot.snapshot)),
            "sha256": snapshot.content_hash,
        }
        assert observation_input == {
            "name": "observations.zip",
            "path": "inputs/observations.zip",
            "file_id": str(observation_file.id),
            "filename": "observations.zip",
            "content_type": "application/zip",
            "size_bytes": len(observation_bytes),
            "sha256": observation_file.content_hash,
        }
        assert world_assets_input["name"] == "world_assets.tar"
        assert world_assets_input["source_kind"] == "spatial_world_assets"
        assert world_assets_input["source_id"] == str(snapshot.id)
        if store is not None:
            external_task_world_helpers.assert_staged_world_assets(
                store,
                run_id=run.id,
                snapshot=snapshot,
                source_bytes=source_bytes,
            )
        assert len(result["output_artifacts"]) == 1
        output = result["output_artifacts"][0]
        output_file = db_session.get(FileAsset, uuid.UUID(output["file_id"]))
        assert output_file is not None
        assert output["sha256"] == output_file.content_hash
        assert output_file.extra_metadata == {
            "source_operation_run_id": str(run.id),
            "external_task_id": str(run.id),
            "external_artifact_name": output["name"],
        }
        output_bytes = get_object_storage().get(output_file.blob_key)
        assert result["world_snapshot_hash"] == snapshot.content_hash
        assert {row.child_entity_id for row in observations} == {robot.id, item.id}
        assert all(row.parent_entity_id == room.id for row in observations)
        first_evidence = next(
            row for row in evidence if row.source_locator.get("effect_index") == 0
        )
        replay = SpatialEvidenceInput(
            source_claim_key="effect:0",
            frame_entity_id=first_evidence.frame_entity_id,
            observer_entity_id=first_evidence.observer_entity_id,
            resolved_entity_id=first_evidence.resolved_entity_id,
            detection_id=None,
            identity_candidates=(),
            position_m=(first_evidence.x_m, first_evidence.y_m, first_evidence.z_m),
            orientation_quaternion_xyzw=(
                first_evidence.qx,
                first_evidence.qy,
                first_evidence.qz,
                first_evidence.qw,
            ),
            observed_at=first_evidence.observed_at,
            confidence=first_evidence.confidence,
            source_locator=first_evidence.source_locator,
        )
        assert (
            persist_spatial_evidence(
                db_session,
                tenant_id=run.tenant_id,
                project_id=run.project_id,
                project_branch_id=run.project_branch_id,
                site_model_id=model.id,
                source_operation_run_id=run.id,
                evidence=replay,
            ).id
            == first_evidence.id
        )
        with pytest.raises(ValueError, match="cannot be rewritten"):
            persist_spatial_evidence(
                db_session,
                tenant_id=run.tenant_id,
                project_id=run.project_id,
                project_branch_id=run.project_branch_id,
                site_model_id=model.id,
                source_operation_run_id=run.id,
                evidence=replace(replay, position_m=(99.0, 0.0, 0.0)),
            )
        if coverage:
            first_ray = coverage[0]
            coverage_replay = SpatialCoverageInput(
                source_claim_key=f"effect:{first_ray.source_locator['effect_index']}",
                frame_entity_id=first_ray.frame_entity_id,
                observer_entity_id=first_ray.observer_entity_id,
                origin_m=(
                    first_ray.origin_x_m,
                    first_ray.origin_y_m,
                    first_ray.origin_z_m,
                ),
                endpoint_m=(
                    first_ray.endpoint_x_m,
                    first_ray.endpoint_y_m,
                    first_ray.endpoint_z_m,
                ),
                terminal_kind=first_ray.terminal_kind,
                observed_at=first_ray.observed_at,
                confidence=first_ray.confidence,
                source_locator=first_ray.source_locator,
            )
            coverage_replay_write = persist_spatial_coverage_evidence(
                db_session,
                tenant_id=run.tenant_id,
                project_id=run.project_id,
                project_branch_id=run.project_branch_id,
                site_model_id=model.id,
                source_operation_run_id=run.id,
                evidence=coverage_replay,
            )
            assert coverage_replay_write.evidence.id == first_ray.id
            assert coverage_replay_write.inserted is False
            with pytest.raises(ValueError, match="cannot be rewritten"):
                persist_spatial_coverage_evidence(
                    db_session,
                    tenant_id=run.tenant_id,
                    project_id=run.project_id,
                    project_branch_id=run.project_branch_id,
                    site_model_id=model.id,
                    source_operation_run_id=run.id,
                    evidence=replace(coverage_replay, endpoint_m=(2.0, 0.0, 0.5)),
                )
        if real_runtime:
            assert len(evidence) == len(observations)
            assert all(row.resolution_status == "resolved" for row in evidence)
            assert all(row.identity_candidates == [] for row in evidence)
            assert result["task_type"] == "isaac.franka.pick_place.v1"
            assert result["observation_count"] > 0
            assert result["result"]["controller"] == "FrankaPickPlace"
            assert output["name"] == "task-report.json"
            assert json.loads(output_bytes) == {
                key: value for key, value in result["result"].items() if key != "output_artifacts"
            }
            evidence_path = os.environ.get("LODGE_REAL_ISAAC_RESULT_PATH")
            if evidence_path:
                Path(evidence_path).write_text(
                    json.dumps(
                        {
                            "code_revision": os.environ.get("LODGE_REAL_ISAAC_CODE_REVISION"),
                            "agent_invocation_path": [
                                "query_ontology_workspace:list_operation_types",
                                "propose_ontology_operation",
                                "control_ontology_operation:execute",
                                "control_ontology_operation:inspect",
                            ],
                            "discovered_operation_type": operation.name,
                            "inspected_operation_status": inspected["operation_run"]["status"],
                            "inspected_progress_status": inspected["operation_run"][
                                "progress_status"
                            ],
                            "operation_run_id": str(run.id),
                            "operation_status": run.status,
                            "project_id": str(project.id),
                            "target_entity_id": str(robot.id),
                            "world_snapshot_id": result["world_snapshot_id"],
                            "world_snapshot_hash": result["world_snapshot_hash"],
                            "snapshot_verified": True,
                            "observation_count": result["observation_count"],
                            "input_artifacts": result["input_artifacts"],
                            "output_artifacts": result["output_artifacts"],
                            "controller_result": result["result"],
                        },
                        indent=2,
                        sort_keys=True,
                    )
                    + "\n",
                    encoding="utf-8",
                )
        else:
            assert result["task_type"] == "test.pose-transfer.v1"
            reconstruction = result["reconstruction"]
            revision = db_session.get(
                SiteModelVersion,
                uuid.UUID(reconstruction["site_model_id"]),
            )
            assert revision is not None
            assert revision.version == model.version + 1
            assert reconstruction == {
                "site_model_id": str(revision.id),
                "version": revision.version,
                "proposal_file_id": result["output_artifacts"][0]["file_id"],
                "entity_count": 3,
                "schema": "lodge.spatial-reconstruction.v1",
                "observed_at": revision.observed_at.isoformat(),
            }
            assert output["name"] == "reconstruction.json"
            assert output_bytes.startswith(b'{"schema":"lodge.spatial-reconstruction.v1"')
            assert {
                key: value for key, value in result["result"].items() if key != "output_artifacts"
            } == {
                "controller": "FakeFranka",
                "frames": 120,
                "verified_input_artifacts": [
                    "world_snapshot.json",
                    "world_assets.tar",
                    "observations.zip",
                ],
                "world_scene": {
                    "schema": "lodge.external-world-scene.v1",
                    "entity_count": 4,
                    "relationship_count": 2,
                    "site_model_source": "site_model/source.glb",
                },
            }
            assert result["observation_count"] == 4
            assert len(evidence) == 3
            assert len(coverage) == 1
            assert coverage[0].terminal_kind == "occupied"
            assert coverage[0].source_locator == {
                "kind": "external_task_coverage",
                "operation_run_id": str(run.id),
                "effect_index": 3,
                "observer_entity_id": str(robot.id),
            }
            resolved_evidence = [row for row in evidence if row.resolution_status == "resolved"]
            ambiguous_evidence = [row for row in evidence if row.resolution_status == "ambiguous"]
            assert {row.resolved_entity_id for row in resolved_evidence} == {robot.id, item.id}
            assert len(ambiguous_evidence) == 1
            assert ambiguous_evidence[0].resolved_entity_id is None
            assert ambiguous_evidence[0].detection_id == "fixture-track-ambiguous-1"
            assert ambiguous_evidence[0].identity_candidates == sorted(
                [
                    {"entity_id": str(robot.id), "likelihood": 0.55},
                    {"entity_id": str(item.id), "likelihood": 0.45},
                ],
                key=lambda candidate: candidate["entity_id"],
            )
            assert store is not None
            submitted = store.get(str(run.id)).request
            assert submitted["input_artifacts"] == result["input_artifacts"]
            assert submitted["roles"]["payload"][0]["geometry"]["kind"] == "box"
            assert submitted["roles"]["payload"][0]["geometry"]["dimensions_m"] == [
                0.05,
                0.05,
                0.05,
            ]
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
        if thread is not None:
            thread.join(timeout=5)
