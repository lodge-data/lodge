"""Model routes bind the model's own storage scope for a tenantless caller.

Object storage is tenant-scoped and fails closed without a scope. A system
administrator calling without an ``X-Tenant-Id`` header has no ambient tenant,
so every model route that reads or writes evidence must bind the owning
model's tenant/project scope itself. Unexpected failures answer with the
structured ``{code, message}`` detail rather than a bare 500.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.config import settings
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.tables.ingestion.column_schema import build_schema_snapshot
from backend.core.tables.transactions import commit_snapshot
from backend.models.access.users import User
from backend.models.modeling.lifecycle import ModelAsset, ModelRun, ModelVersion
from backend.models.modeling.serving import ModelDeployment, ModelInferenceRequest
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.modeling import (
    deployments,
    inference,
    inference_admission,
    inference_response,
    releases,
)
from backend.modules.modeling.cards import create_version_card
from backend.modules.object_storage import project_storage_scope
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.object_storage.tenant_scoped import TenantScopedBackend
from backend.tests.integration.modeling.test_modeling_inference import _seed_ready_deployment
from backend.tests.support.model_inference_fixtures import capture_test_run
from backend.tests.support.model_inference_fixtures import model_actor as model_actor

pytestmark = pytest.mark.integration


def _scoped_storage(monkeypatch: pytest.MonkeyPatch, root: Path) -> TenantScopedBackend:
    monkeypatch.setattr(settings, "object_storage_tenant_scoped", True)
    scoped = TenantScopedBackend(
        LocalFilesystemBackend(root, signing_secret="test-signing-secret-32-chars")
    )
    for module in (releases, deployments, inference, inference_admission, inference_response):
        monkeypatch.setattr(module, "get_object_storage", lambda: scoped)
    return scoped


def _put(scoped: TenantScopedBackend, project: Project, key: str, payload: bytes) -> str:
    with project_storage_scope(project.tenant_id, project.id):
        scoped.put(key, payload, content_type="application/json")
    return hashlib.sha256(payload).hexdigest()


def _evaluated_candidate(
    session: Session,
    scoped: TenantScopedBackend,
    project: Project,
    actor: User,
) -> tuple[ModelDeployment, ModelVersion, ModelRun]:
    deployment = _seed_ready_deployment(session, project=project, actor=actor)
    version = session.get(ModelVersion, deployment.model_version_id)
    training = session.get(ModelRun, version.training_run_id) if version else None
    assert version is not None and training is not None
    version.state = "candidate"
    session.add(version)
    create_version_card(
        session,
        model=session.get(ModelAsset, version.model_id),
        version=version,
        actor_id=actor.id,
        documentation_markdown="# Seeded model\n\nA test model.\n",
    )
    result_key = f"models/runs/{uuid.uuid4()}/result.json"
    result_hash = _put(
        scoped,
        project,
        result_key,
        json.dumps({"metrics": {"accuracy": 0.9}}).encode(),
    )
    frame = pd.DataFrame({"value": [2.0], "label": ["public-evaluation"]})
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Independent evaluation input",
        pg_table_name=f"data_{uuid.uuid4().hex}",
        columns=build_schema_snapshot(frame),
        row_count=0,
        storage_format="native",
    )
    session.add(table)
    session.flush()
    snapshot = commit_snapshot(
        session,
        datatable_id=table.id,
        df=frame,
        schema_snapshot=table.columns,
        idempotency_key="independent-evaluation-input",
    )
    evaluation = ModelRun(
        **training.model_dump(
            include={
                "tenant_id",
                "project_id",
                "model_id",
                "status",
                "phase",
                "progress",
                "compute_profile_id",
                "requested_instances",
                "max_runtime_seconds",
                "provider",
                "run_spec",
                "input_manifest_key",
                "input_manifest_sha256",
                "output_prefix",
                "reserved_cost_microusd",
                "requested_by",
                "admitted_at",
                "completed_at",
            }
        ),
        run_kind="evaluate",
        input_bindings=[
            {
                "role": "evaluation",
                "table_id": str(table.id),
                "transaction_id": str(snapshot.transaction_id),
            }
        ],
        source_model_version_id=version.id,
    )
    evaluation.status, evaluation.phase = "queued", "admitted"
    capture_test_run(session, evaluation)
    evaluation.status, evaluation.phase = "succeeded", "completed"
    evaluation.result_manifest_key = result_key
    evaluation.result_manifest_sha256 = result_hash
    session.add(evaluation)
    session.commit()
    return deployment, version, evaluation


def test_tenantless_admin_approves_a_model_version(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    scoped = _scoped_storage(monkeypatch, tmp_path)
    deployment, version, evaluation = _evaluated_candidate(db_session, scoped, project, admin_user)
    assert get_tenant_id() is None

    response = admin_client.post(
        f"/api/models/{deployment.model_id}/versions/{version.id}/approve",
        json={"evaluation_run_id": str(evaluation.id)},
    )

    assert response.status_code == 200, response.text
    assert response.json()["state"] == "approved"


def test_tenantless_admin_creates_a_deployment(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    scoped = _scoped_storage(monkeypatch, tmp_path)
    environment_hash = _put(scoped, project, "models/test/environment.json", b'{"python":"3.12"}')
    existing = _seed_ready_deployment(
        db_session,
        project=project,
        actor=admin_user,
        version_overrides={"environment_lock_sha256": environment_hash},
    )
    existing.status = "stopped"
    version = db_session.get(ModelVersion, existing.model_version_id)
    assert version is not None
    db_session.add_all([existing, version])
    db_session.commit()
    monkeypatch.setattr(
        "backend.api.modeling.serving_routes.dispatch_model_deployment",
        lambda _id, **_kwargs: None,
    )
    monkeypatch.setattr(deployments, "serving_blob_url", lambda *_args: "https://blob.test/x")

    response = admin_client.post(
        f"/api/models/{existing.model_id}/deployments",
        json={"channel": "production", "serving_profile_id": str(existing.serving_profile_id)},
    )

    assert response.status_code == 202, response.text
    created = db_session.get(ModelDeployment, uuid.UUID(response.json()["id"]))
    assert created is not None
    with project_storage_scope(project.tenant_id, project.id):
        assert scoped.exists(created.serving_manifest_key)


def test_tenantless_admin_runs_live_inference(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    scoped = _scoped_storage(monkeypatch, tmp_path)
    deployment = _seed_ready_deployment(db_session, project=project, actor=admin_user)

    class _Client:
        def __init__(self, _config: Any) -> None:
            pass

        def predict(self, **kwargs: Any) -> tuple[dict[str, Any], str]:
            return (
                {
                    "request_id": kwargs["payload"]["request_id"],
                    "deployment_id": str(deployment.id),
                    "model_version_id": str(deployment.model_version_id),
                    "predictions": [{"prediction": "yes"}],
                    "telemetry": {"cold_start": False},
                },
                "azure-request",
            )

    monkeypatch.setattr(inference, "AzureModelInferenceClient", _Client)
    monkeypatch.setattr(
        inference,
        "AzureModelInferenceConfig",
        SimpleNamespace(from_settings=lambda _settings: object()),
    )

    response = admin_client.post(
        f"/api/model-deployments/{deployment.id}/infer",
        json={"rows": [{"value": 1.0}]},
        headers={"Idempotency-Key": "tenantless-admin"},
    )

    assert response.status_code == 200, response.text
    request = db_session.get(ModelInferenceRequest, uuid.UUID(response.json()["request_id"]))
    assert request is not None and request.output_object_key is not None
    with project_storage_scope(project.tenant_id, project.id):
        assert scoped.exists(request.input_object_key)
        assert scoped.exists(request.output_object_key)


@pytest.mark.parametrize(
    "path",
    [
        "/api/models/{model_id}",
        "/api/models/{model_id}/runs",
        "/api/models/{model_id}/versions",
        "/api/models/{model_id}/releases",
        "/api/models/{model_id}/model-cards",
        "/api/models/{model_id}/deployments",
    ],
)
def test_tenantless_admin_reads_model_routes(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    path: str,
) -> None:
    deployment = _seed_ready_deployment(db_session, project=project, actor=admin_user)

    response = admin_client.get(path.format(model_id=deployment.model_id))

    assert response.status_code == 200, response.text


def test_unexpected_failure_returns_a_structured_error(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    scoped = _scoped_storage(monkeypatch, tmp_path)
    deployment, version, evaluation = _evaluated_candidate(db_session, scoped, project, admin_user)

    def explode(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("unexpected")

    monkeypatch.setattr("backend.api.modeling.version_routes.approve_model_version", explode)

    response = admin_client.post(
        f"/api/models/{deployment.model_id}/versions/{version.id}/approve",
        json={"evaluation_run_id": str(evaluation.id)},
    )

    assert response.status_code == 500
    assert response.json()["detail"]["code"] == "model_request_failed"


def test_handled_errors_keep_their_own_response(admin_client: TestClient) -> None:
    response = admin_client.get(f"/api/models/{uuid.uuid4()}")

    assert response.status_code == 404
    assert response.json()["detail"] == "Model not found"


def test_evaluation_manifest_storage_failure_is_a_structured_503(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    scoped = _scoped_storage(monkeypatch, tmp_path)
    deployment, version, evaluation = _evaluated_candidate(db_session, scoped, project, admin_user)
    evaluation.result_manifest_key = "models/runs/missing/result.json"
    db_session.add(evaluation)
    db_session.commit()

    response = admin_client.post(
        f"/api/models/{deployment.model_id}/versions/{version.id}/approve",
        json={"evaluation_run_id": str(evaluation.id)},
    )

    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "evaluation_evidence_unavailable"
    db_session.refresh(version)
    assert version.state == "candidate"
