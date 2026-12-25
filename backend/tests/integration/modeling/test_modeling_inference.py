"""Live inference admission, evidence, telemetry, and quota integration tests."""

from __future__ import annotations

import hashlib
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any, Iterator

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.modeling.lifecycle import (
    ModelAsset,
    ModelVersion,
)
from backend.models.modeling.serving import (
    ModelDeployment,
    ModelInferenceRequest,
)
from backend.models.projects.projects import Project
from backend.modules.modeling import (
    deployments,
    inference,
    inference_admission,
    inference_response,
    inference_routing,
    runner_inference,
)
from backend.modules.modeling.azure_container_apps import AzureInferenceRequestError
from backend.modules.modeling.inference import ModelInferenceError
from backend.modules.modeling.serving_capacity import read_serving_capacity
from backend.tests.support.model_inference_fixtures import _seed_ready_deployment
from backend.tests.support.model_inference_fixtures import model_actor as model_actor

pytestmark = pytest.mark.integration


class _MemoryStorage:
    def __init__(self) -> None:
        self.values: dict[str, bytes] = {}

    def put(self, key: str, data: bytes, *, content_type: str | None = None) -> None:
        del content_type
        self.values[key] = data

    def get(self, key: str) -> bytes:
        return self.values[key]


def test_custom_training_artifact_requires_managed_platform_artifact(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    deployment = _seed_ready_deployment(
        db_session, project=project, actor=admin_user, runtime_kind="approved_custom"
    )
    model = db_session.get(ModelAsset, deployment.model_id)
    version = db_session.get(ModelVersion, deployment.model_version_id)
    assert model is not None and version is not None

    with pytest.raises(
        deployments.ModelDeploymentError,
        match="not a Lodge-managed platform artifact",
    ):
        deployments._active_release(db_session, model=model, channel="production")


def _patch_storage_and_session(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
) -> _MemoryStorage:
    storage = _MemoryStorage()

    @contextmanager
    def same_session() -> Iterator[Session]:
        yield db_session

    monkeypatch.setattr(inference, "get_object_storage", lambda: storage)
    monkeypatch.setattr(inference_admission, "get_object_storage", lambda: storage)
    monkeypatch.setattr(inference_response, "get_object_storage", lambda: storage)
    monkeypatch.setattr(inference_routing, "get_object_storage", lambda: storage)
    monkeypatch.setattr(runner_inference, "get_object_storage", lambda: storage)
    monkeypatch.setattr(inference.db_session_runtime, "get_session", same_session)
    monkeypatch.setattr(
        inference,
        "AzureModelInferenceConfig",
        SimpleNamespace(from_settings=lambda _settings: object()),
    )
    return storage


def test_inference_persists_complete_evidence_telemetry_cost_and_replay(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deployment = _seed_ready_deployment(db_session, project=project, actor=admin_user)
    storage = _patch_storage_and_session(monkeypatch, db_session)

    class _Client:
        def __init__(self, _config: Any) -> None:
            pass

        def predict(self, **kwargs: Any) -> tuple[dict[str, Any], str]:
            assert kwargs["fqdn"] == "model.azurecontainerapps.io"
            request = db_session.get(
                ModelInferenceRequest,
                uuid.UUID(kwargs["payload"]["request_id"]),
            )
            assert request is not None and request.status == "running"
            return (
                {
                    "request_id": kwargs["payload"]["request_id"],
                    "deployment_id": str(deployment.id),
                    "model_version_id": str(deployment.model_version_id),
                    "predictions": [{"prediction": "yes", "probabilities": {"yes": 0.9}}],
                    "telemetry": {
                        "cold_start": True,
                        "model_load_ms": 123.5,
                        "inference_ms": 4.25,
                    },
                },
                "azure-request",
            )

    monkeypatch.setattr(inference, "AzureModelInferenceClient", _Client)
    rows = [{"value": 42.5}]
    admission = inference.admit_inference(
        db_session,
        deployment_id=deployment.id,
        actor_id=admin_user.id,
        idempotency_key="same-request",
        rows=rows,
    )
    db_session.commit()

    response = inference.execute_inference(admission.request_id)

    request = db_session.get(ModelInferenceRequest, admission.request_id)
    assert request is not None
    assert response.predictions == [{"prediction": "yes", "probabilities": {"yes": 0.9}}]
    assert request.cold_start is True
    assert request.model_load_ms == 123.5
    assert request.model_inference_ms == 4.25
    assert request.provider_request_id == "azure-request"
    assert request.accrued_cost_microusd > 0
    assert storage.get(request.input_object_key) == b'{"rows":[{"value":42.5}]}'
    stored_output_hash = hashlib.sha256(storage.get(request.output_object_key or "")).hexdigest()
    assert stored_output_hash == request.output_sha256

    replay = inference.admit_inference(
        db_session,
        deployment_id=deployment.id,
        actor_id=admin_user.id,
        idempotency_key="same-request",
        rows=rows,
    )
    assert replay.request_id == request.id
    assert replay.replay is not None and replay.replay.predictions == response.predictions


def test_inference_enforces_rate_limit_and_preserves_full_provider_failure(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deployment = _seed_ready_deployment(
        db_session,
        project=project,
        actor=admin_user,
        max_requests_per_minute=1,
    )
    storage = _patch_storage_and_session(monkeypatch, db_session)
    failure = ("provider-detail-" + "x" * 10_000).encode()

    class _Client:
        def __init__(self, _config: Any) -> None:
            pass

        def predict(self, **_kwargs: Any) -> tuple[dict[str, Any], str | None]:
            raise AzureInferenceRequestError(503, failure)

    monkeypatch.setattr(inference, "AzureModelInferenceClient", _Client)
    admission = inference.admit_inference(
        db_session,
        deployment_id=deployment.id,
        actor_id=admin_user.id,
        idempotency_key="failure",
        rows=[{"value": 1}],
    )
    db_session.commit()

    with pytest.raises(ModelInferenceError, match="HTTP 503"):
        inference.execute_inference(admission.request_id)

    request = db_session.get(ModelInferenceRequest, admission.request_id)
    assert request is not None and request.status == "failed"
    assert request.output_size_bytes == len(failure)
    assert storage.get(request.output_object_key or "") == failure
    assert request.terminal_error_message == failure.decode()
    with pytest.raises(ModelInferenceError) as exc_info:
        inference.admit_inference(
            db_session,
            deployment_id=deployment.id,
            actor_id=admin_user.id,
            idempotency_key="second",
            rows=[{"value": 2}],
        )
    assert exc_info.value.code == "inference_rate_exceeded"


def test_policy_quota_and_capacity_aggregate_across_deployments(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    deployment = _seed_ready_deployment(
        db_session,
        project=project,
        actor=admin_user,
        max_concurrent_requests=1,
    )
    sibling = ModelDeployment(
        tenant_id=deployment.tenant_id,
        project_id=deployment.project_id,
        model_id=deployment.model_id,
        model_version_id=deployment.model_version_id,
        model_release_id=deployment.model_release_id,
        serving_profile_id=deployment.serving_profile_id,
        inference_policy_id=deployment.inference_policy_id,
        channel="staging",
        status="ready",
        phase="ready_scale_to_zero",
        progress={},
        provider_app_name=f"lodge-md-{uuid.uuid4().hex[:20]}",
        provider_fqdn="sibling.azurecontainerapps.io",
        region=deployment.region,
        min_replicas=0,
        max_replicas=deployment.max_replicas,
        serving_manifest_key="models/test/sibling-serving.json",
        serving_manifest_sha256="f" * 64,
        requested_by=admin_user.id,
        provisioned_at=datetime.now(timezone.utc),
    )
    db_session.add(sibling)
    db_session.flush()
    db_session.add(
        ModelInferenceRequest(
            tenant_id=deployment.tenant_id,
            deployment_id=sibling.id,
            project_id=deployment.project_id,
            model_id=deployment.model_id,
            model_version_id=deployment.model_version_id,
            requested_by=admin_user.id,
            idempotency_key="sibling-running",
            status="running",
            row_count=1,
            request_size_bytes=22,
            input_object_key="models/test/sibling-input.json",
            input_sha256="1" * 64,
            started_at=datetime.now(timezone.utc),
        )
    )
    db_session.commit()

    capacity = read_serving_capacity(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    assert capacity.active_deployments == 2
    assert capacity.concurrent_requests == 1

    with pytest.raises(ModelInferenceError) as exc_info:
        inference.admit_inference(
            db_session,
            deployment_id=deployment.id,
            actor_id=admin_user.id,
            idempotency_key="blocked-by-sibling",
            rows=[{"value": 2}],
        )
    assert exc_info.value.code == "inference_concurrency_exceeded"
