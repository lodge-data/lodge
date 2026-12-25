"""A model decision remains a governed, durable ontology operation."""

from __future__ import annotations

from sqlmodel import Session, select

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.operation_progress import OperationProgress
from backend.models.modeling.serving import ModelInferenceRequest
from backend.models.projects.projects import Project
from backend.modules.modeling import inference
from backend.modules.ontology.operations import (
    approve_operation_run,
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)
from backend.modules.ontology.operations.model_inference import (
    OPERATION_MODEL_INFERENCE_PROGRESS_KIND,
    execute_model_inference,
)
from backend.tests.integration.modeling.test_modeling_inference import (
    _patch_storage_and_session,
    _seed_ready_deployment,
)
from backend.tests.support.alert_seed_helpers import operational_facility_type
from backend.tests.support.model_inference_fixtures import model_actor as model_actor


def test_operation_model_inference_admits_scores_and_writes_with_provenance(
    db_session: Session,
    project: Project,
    admin_user,
    monkeypatch,
) -> None:
    operational_facility_type(db_session, project, name="decision_target")
    deployment = _seed_ready_deployment(db_session, project=project, actor=admin_user)
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="decision_target",
        canonical_name="Application 42",
        properties={"observed_value": 42.0},
    )
    db_session.add(target)
    db_session.flush()
    operation_type = create_operation_type(
        db_session,
        project=project,
        name="score_application",
        display_name="Score application",
        target_entity_type="decision_target",
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter="model_inference",
        adapter_config={
            "deployment_id": str(deployment.id),
            "input_mapping": {"value": {"source": "target_property", "key": "observed_value"}},
            "output_mapping": {
                "model_decision": "prediction",
                "model_probabilities": "probabilities",
            },
        },
        actor_id=admin_user.id,
    )
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=target,
        parameters={},
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    approve_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    monkeypatch.setattr(
        "backend.modules.ontology.operations.worker_dispatch.schedule_operation_worker",
        lambda *_args, **_kwargs: None,
    )
    _patch_storage_and_session(monkeypatch, db_session)
    execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    db_session.commit()

    request = db_session.exec(
        select(ModelInferenceRequest).where(
            ModelInferenceRequest.idempotency_key == f"ontology-operation:{run.id}"
        )
    ).one()
    assert request.status == "admitted"
    assert run.status == "executing"
    assert run.result["inference_request_id"] == str(request.id)

    class Client:
        def __init__(self, _config):
            pass

        def predict(self, **kwargs):
            return {
                "request_id": kwargs["payload"]["request_id"],
                "deployment_id": str(deployment.id),
                "model_version_id": str(deployment.model_version_id),
                "predictions": [
                    {"prediction": "approve", "probabilities": {"approve": 0.93, "deny": 0.07}}
                ],
                "telemetry": {"cold_start": True, "model_load_ms": 85.0, "inference_ms": 3.2},
            }, "azure-operation"

    monkeypatch.setattr(inference, "AzureModelInferenceClient", Client)
    execute_model_inference(db_session, run_id=run.id)
    db_session.commit()

    db_session.refresh(run)
    db_session.refresh(target)
    progress = db_session.exec(
        select(OperationProgress).where(
            OperationProgress.operation_kind == OPERATION_MODEL_INFERENCE_PROGRESS_KIND,
            OperationProgress.operation_id == run.id,
        )
    ).one()
    assert run.status == "succeeded"
    assert target.properties["model_decision"] == "approve"
    assert target.properties["model_probabilities"] == {"approve": 0.93, "deny": 0.07}
    assert run.result["input_sha256"] == request.input_sha256
    assert run.result["output_sha256"] == request.output_sha256
    assert run.result["accrued_cost_microusd"] == request.accrued_cost_microusd > 0
    assert progress.stage == "succeeded"
    assert progress.status == "completed"
