"""Exact owner-bound inference progress, cancellation and result recovery."""

import uuid

import pytest

from backend.modules.modeling import inference, runner_inference
from backend.tests.integration.modeling.test_runner_inference import _case
from backend.tests.support.model_inference_fixtures import model_actor as model_actor

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("completed", [False, True])
def test_exact_request_status_cancel_and_result_are_owner_bound(
    db_session,
    project,
    admin_user,
    monkeypatch,
    model_actor,
    admin_client,
    completed,
):
    from backend.tests.support.http_fixtures import _create_user, _token_for

    deployment, request, runner, _, _, _ = _case(db_session, project, admin_user, monkeypatch)
    runner_inference.record_capabilities(db_session, runner, [])
    if completed:

        class Azure:
            def __init__(self, config):
                pass

            def predict(self, **kwargs):
                return {
                    "request_id": str(request.id),
                    "deployment_id": str(deployment.id),
                    "model_version_id": str(deployment.model_version_id),
                    "predictions": [{"prediction": "complete"}],
                    "telemetry": {},
                }, "completed-provider"

        monkeypatch.setattr(inference, "AzureModelInferenceClient", Azure)
        result = inference.execute_inference(request.id)
    path = (
        f"/api/model-deployments/{deployment.id}/inference-requests/by-key/"
        f"{request.idempotency_key}"
    )
    status = admin_client.get(path)
    assert status.status_code == 200, status.text
    assert status.json()["request_id"] == str(request.id)
    assert status.json()["input_sha256"] == request.input_sha256
    assert admin_client.get(path + "-different").status_code == 404
    original = admin_client.headers["Authorization"]
    other = _create_user(db_session, email=f"other-{uuid.uuid4().hex}@test.local", is_admin=True)
    admin_client.headers["Authorization"] = "Bearer " + _token_for(other)
    assert admin_client.get(path).status_code == 404
    assert admin_client.get(f"/api/model-inference-requests/{request.id}/result").status_code == 404
    assert (
        admin_client.post(f"/api/model-inference-requests/{request.id}/cancel").status_code == 404
    )
    admin_client.headers["Authorization"] = original
    cancelled = admin_client.post(f"/api/model-inference-requests/{request.id}/cancel")
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["input_sha256"] == request.input_sha256
    again = admin_client.post(f"/api/model-inference-requests/{request.id}/cancel")
    assert again.json() == cancelled.json()
    if completed:
        assert (
            cancelled.json()["status"] == "succeeded" and not cancelled.json()["cancel_requested"]
        )
        recovered = admin_client.get(f"/api/model-inference-requests/{request.id}/result")
        assert (
            recovered.status_code == 200
            and recovered.json()["output_sha256"] == result.output_sha256
        )
    else:
        assert cancelled.json()["phase"] == "cancelled" and cancelled.json()["cancel_requested"]
        db_session.refresh(request)
        assert request.status == "failed" and request.routing_state["cancel_requested_by"] == str(
            admin_user.id
        )


def test_cancel_rechecks_current_authority_after_acquiring_the_row_lock(
    db_session,
    project,
    admin_user,
    monkeypatch,
    model_actor,
    admin_client,
):
    from fastapi import HTTPException

    from backend.api.modeling import serving_routes

    _, request, _, _, _, _ = _case(db_session, project, admin_user, monkeypatch)
    original = serving_routes.require_serving_intent
    calls = []

    def current_intent(*args, **kwargs):
        calls.append(True)
        if len(calls) == 2:
            raise HTTPException(403, "Model access was revoked while waiting")
        return original(*args, **kwargs)

    monkeypatch.setattr(serving_routes, "require_serving_intent", current_intent)
    response = admin_client.post(f"/api/model-inference-requests/{request.id}/cancel")
    assert response.status_code == 403
    db_session.refresh(request)
    assert request.status == "admitted" and not request.routing_state.get("cancel_requested_at")


def test_inflight_cancellation_returns_real_error_and_matching_status(
    db_session, project, admin_user, monkeypatch, model_actor, admin_client
):
    from fastapi import HTTPException

    from backend.api.modeling.serving_routes import _raise_modeling_error
    from backend.modules.modeling.errors import ModelInferenceError

    deployment, request, runner, _, _, _ = _case(db_session, project, admin_user, monkeypatch)
    runner_inference.record_capabilities(db_session, runner, [])
    path = (
        f"/api/model-deployments/{deployment.id}/inference-requests/by-key/"
        f"{request.idempotency_key}"
    )
    observed = {}

    class Azure:
        def __init__(self, config):
            pass

        def predict(self, **kwargs):
            observed["accepted"] = admin_client.get(path)
            observed["cancel"] = admin_client.post(
                f"/api/model-inference-requests/{request.id}/cancel"
            )
            return {
                "request_id": str(request.id),
                "deployment_id": str(deployment.id),
                "model_version_id": str(deployment.model_version_id),
                "predictions": [{"prediction": "complete"}],
                "telemetry": {},
            }, "completed-provider"

    monkeypatch.setattr(inference, "AzureModelInferenceClient", Azure)
    with pytest.raises(ModelInferenceError) as failure:
        inference.execute_inference(request.id)
    with pytest.raises(HTTPException) as response:
        _raise_modeling_error(failure.value)
    assert response.value.status_code == 409
    assert response.value.detail["code"] == "inference_cancelled"
    assert observed["accepted"].status_code == 200
    assert observed["accepted"].json()["input_sha256"] == request.input_sha256
    assert observed["accepted"].json()["status"] == "running"
    assert observed["cancel"].status_code == 200
    final = admin_client.get(path)
    assert final.status_code == 200
    assert final.json() == observed["cancel"].json()
    assert final.json()["phase"] == "cancelled"
    assert final.json()["error_code"] == "inference_cancelled"
