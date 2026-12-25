"""Governed runner inference, pure fallback fencing, identity and tenant isolation."""

from __future__ import annotations

import json
import uuid
from contextlib import contextmanager
from datetime import timedelta

import pytest

from backend.models.base import utcnow
from backend.models.modeling.serving import ModelInferenceRequest
from backend.modules.modeling import inference, inference_routing, runner_inference
from backend.modules.modeling.runner_inference_contracts import (
    RunnerInferenceCapability,
    RunnerInferenceCompletion,
)
from backend.modules.modeling.runner_protocol import RunnerIdentity, RunnerProtocolError
from backend.modules.modeling.runner_registry import register_runner
from backend.tests.integration.modeling.test_modeling_inference import _patch_storage_and_session
from backend.tests.support.model_inference_fixtures import _seed_ready_deployment
from backend.tests.support.model_inference_fixtures import model_actor as model_actor

pytestmark = pytest.mark.integration


def _case(session, project, actor, monkeypatch, *, rows=None, source_refs=None):
    deployment = _seed_ready_deployment(
        session,
        project=project,
        actor=actor,
        runtime_kind="approved_custom",
        training_spec={"kind": "lodge_managed_import"},
        release_policy={"entity_encoder": {"enabled": True}},
    )
    storage = _patch_storage_and_session(monkeypatch, session)
    admitted = inference.admit_inference(
        session,
        deployment_id=deployment.id,
        actor_id=actor.id,
        idempotency_key=uuid.uuid4().hex,
        rows=rows if rows is not None else [{"value": "complete input " * 3000}],
        source_refs=source_refs,
    )
    session.commit()
    request = session.get(ModelInferenceRequest, admitted.request_id)
    identity = inference_routing._identity(session, request)
    row, _ = register_runner(
        session,
        tenant_id=project.tenant_id,
        name="local-inference-" + uuid.uuid4().hex[:8],
        labels=["tenant-compute"],
        actor_id=actor.id,
    )
    session.commit()
    runner = RunnerIdentity(row.id, row.tenant_id, row.name, tuple(row.labels))
    capability = RunnerInferenceCapability(identity=identity, available=True)
    runner_inference.record_capabilities(session, runner, [capability])

    @contextmanager
    def sessions():
        yield session

    return deployment, request, runner, capability, storage, sessions


def _completion(claim, prediction="local"):
    return RunnerInferenceCompletion(
        lease_token=claim.lease_token,
        input_sha256=claim.input_sha256,
        identity=claim.identity,
        outcome="succeeded",
        response={
            "request_id": str(claim.request_id),
            "deployment_id": str(claim.deployment_id),
            "model_version_id": str(claim.model_version_id),
            "predictions": [{"prediction": prediction}],
            "telemetry": {"inference_ms": 12, "cold_start": False},
        },
    )


def test_local_inference_keeps_full_input_and_one_saved_result(
    db_session,
    project,
    admin_user,
    monkeypatch,
    model_actor,
):
    deployment, request, runner, capability, storage, sessions = _case(
        db_session,
        project,
        admin_user,
        monkeypatch,
    )
    claims = []

    def local(_seconds):
        claim = runner_inference.claim_inference(sessions, runner, [capability])
        assert claim is not None
        claims.append(claim)
        assert claim.rows == [{"value": "complete input " * 3000}]
        runner_inference.complete_inference(db_session, runner, request.id, _completion(claim))

    monkeypatch.setattr(inference_routing.time, "sleep", local)
    monkeypatch.setattr(
        inference, "AzureModelInferenceClient", lambda *args: pytest.fail("local must be preferred")
    )
    result = inference.execute_inference(request.id)
    assert len(claims) == 1
    assert result.predictions == [{"prediction": "local"}]
    assert result.telemetry["route"] == "runner"
    assert result.telemetry["runner_name"] == runner.name
    assert "identity" not in result.telemetry and "runner_id" not in result.telemetry
    assert result.accrued_cost_microusd == 0
    db_session.refresh(request)
    assert request.status == "succeeded" and request.provider_request_id == f"runner:{runner.id}"
    assert request.routing_state["identity"] == capability.identity.model_dump()
    assert request.routing_state["runner_id"] == str(runner.id)
    assert json.loads(storage.get(request.input_object_key))["rows"] == claims[0].rows
    assert json.loads(storage.get(request.output_object_key))["predictions"] == result.predictions


def test_lost_local_lease_is_fenced_before_single_azure_fallback(
    db_session,
    project,
    admin_user,
    monkeypatch,
    model_actor,
):
    deployment, request, runner, capability, storage, sessions = _case(
        db_session,
        project,
        admin_user,
        monkeypatch,
    )
    claims, calls = [], []

    def disappear(_seconds):
        claim = runner_inference.claim_inference(sessions, runner, [capability])
        assert claim is not None
        claims.append(claim)
        request.routing_state = {
            **request.routing_state,
            "lease_expires_at": (utcnow() - timedelta(seconds=1)).isoformat(),
        }
        db_session.add(request)
        db_session.commit()

    class Azure:
        def __init__(self, config):
            pass

        def predict(self, **kwargs):
            calls.append(kwargs)
            with pytest.raises(RunnerProtocolError, match="lease"):
                runner_inference.complete_inference(
                    db_session, runner, request.id, _completion(claims[0], "late")
                )
            return {
                "request_id": str(request.id),
                "deployment_id": str(deployment.id),
                "model_version_id": str(deployment.model_version_id),
                "predictions": [{"prediction": "azure"}],
                "telemetry": {},
            }, "azure-once"

    monkeypatch.setattr(inference_routing.time, "sleep", disappear)
    monkeypatch.setattr(inference, "AzureModelInferenceClient", Azure)
    result = inference.execute_inference(request.id)
    assert len(calls) == 1 and calls[0]["timeout_seconds"] > 0
    assert result.predictions == [{"prediction": "azure"}]
    assert result.telemetry["fallback_reason"] == "runner_offline"
    assert result.telemetry["route"] == "azure_container_apps"


@pytest.mark.parametrize("before_claim", [True, False])
def test_unavailable_identity_can_fall_back_but_invalid_claimed_result_is_terminal(
    db_session,
    project,
    admin_user,
    monkeypatch,
    model_actor,
    before_claim,
):
    deployment, request, runner, capability, _, sessions = _case(
        db_session, project, admin_user, monkeypatch
    )
    calls = []
    if before_claim:
        capability.available = False
        capability.unavailable_reason = "identity_invalid"
        runner_inference.record_capabilities(db_session, runner, [capability])
    else:

        def report_invalid(_seconds):
            claim = runner_inference.claim_inference(sessions, runner, [capability])
            body = _completion(claim)
            body.input_sha256 = "0" * 64
            runner_inference.complete_inference(db_session, runner, request.id, body)

        monkeypatch.setattr(inference_routing.time, "sleep", report_invalid)

    class Azure:
        def __init__(self, config):
            pass

        def predict(self, **kwargs):
            calls.append(kwargs)
            return {
                "request_id": str(request.id),
                "deployment_id": str(deployment.id),
                "model_version_id": str(deployment.model_version_id),
                "predictions": [{"prediction": "azure"}],
                "telemetry": {},
            }, "azure-once"

    monkeypatch.setattr(inference, "AzureModelInferenceClient", Azure)
    if before_claim:
        result = inference.execute_inference(request.id)
        assert (
            len(calls) == 1 and result.telemetry["fallback_reason"] == "runner_identity_unavailable"
        )
    else:
        with pytest.raises(inference.ModelInferenceError, match="Local inference failed"):
            inference.execute_inference(request.id)
        assert calls == []
        db_session.refresh(request)
        assert request.status == "failed" and request.accrued_cost_microusd == 0


def test_runner_cannot_claim_another_tenant_or_change_input_identity(
    db_session,
    project,
    admin_user,
    monkeypatch,
    model_actor,
):
    _, request, runner, capability, _, sessions = _case(
        db_session, project, admin_user, monkeypatch
    )
    request.status = "running"
    request.started_at = utcnow()
    request.routing_state = {
        "phase": "waiting",
        "identity": capability.identity.model_dump(),
        "deadline": (utcnow() + timedelta(seconds=30)).isoformat(),
        "claim_deadline": (utcnow() + timedelta(seconds=5)).isoformat(),
    }
    db_session.add(request)
    db_session.commit()
    other = RunnerIdentity(uuid.uuid4(), uuid.uuid4(), "other", ("tenant-compute",))
    assert runner_inference.claim_inference(sessions, other, [capability]) is None
    claim = runner_inference.claim_inference(sessions, runner, [capability])
    assert claim is not None
    forged = _completion(claim)
    forged.lease_token = "different-lease"
    with pytest.raises(RunnerProtocolError, match="lease"):
        runner_inference.complete_inference(db_session, runner, request.id, forged)
    with pytest.raises(RunnerProtocolError, match="lease"):
        runner_inference.heartbeat_inference(db_session, runner, request.id, "different-lease")
    body = _completion(claim)
    body.input_sha256 = "0" * 64
    runner_inference.complete_inference(db_session, runner, request.id, body)
    db_session.refresh(request)
    assert request.routing_state["phase"] == "reported"
    assert request.routing_state["outcome"] == "failed"


@pytest.mark.parametrize("field,value", [("telemetry", "invalid"), ("predictions", [None])])
def test_invalid_local_output_is_terminal_and_keeps_complete_provider_bytes(
    db_session,
    project,
    admin_user,
    monkeypatch,
    model_actor,
    field,
    value,
):
    _, request, runner, capability, storage, sessions = _case(
        db_session, project, admin_user, monkeypatch
    )
    reports = []

    def bad_output(_seconds):
        claim = runner_inference.claim_inference(sessions, runner, [capability])
        body = _completion(claim)
        body.response[field] = value
        reports.append(inference._canonical_json(body.response))
        runner_inference.complete_inference(db_session, runner, request.id, body)

    monkeypatch.setattr(inference_routing.time, "sleep", bad_output)
    monkeypatch.setattr(
        inference,
        "AzureModelInferenceClient",
        lambda *args: pytest.fail("invalid output cannot fall back"),
    )
    with pytest.raises(inference.ModelInferenceError, match="does not match"):
        inference.execute_inference(request.id)
    db_session.refresh(request)
    assert request.status == "failed" and storage.get(request.output_object_key) == reports[0]
    from backend.api.modeling.serving_routes import _inference_status

    assert request.terminal_error_message == reports[0].decode()
    assert _inference_status(request).error_message == "Prediction failed."


def test_local_context_rejection_keeps_complete_evidence_and_never_falls_back(
    db_session,
    project,
    admin_user,
    monkeypatch,
    model_actor,
):
    from backend.api.modeling.serving_routes import _inference_status

    _, request, runner, capability, storage, sessions = _case(
        db_session, project, admin_user, monkeypatch
    )
    detail = "The complete input has 5000 tokens; this model accepts at most 4096."

    def reject(_seconds):
        claim = runner_inference.claim_inference(sessions, runner, [capability])
        body = _completion(claim)
        body.outcome = "failed"
        body.response = {
            "code": "runner_response_rejected",
            "status": 413,
            "response": {"detail": detail},
        }
        runner_inference.complete_inference(db_session, runner, request.id, body)

    monkeypatch.setattr(inference_routing.time, "sleep", reject)
    monkeypatch.setattr(
        inference,
        "AzureModelInferenceClient",
        lambda *args: pytest.fail("context rejection cannot fall back"),
    )
    with pytest.raises(inference.ModelInferenceError) as rejected:
        inference.execute_inference(request.id)
    assert rejected.value.status_code == 413 and rejected.value.message == detail
    db_session.refresh(request)
    assert _inference_status(request).error_message == detail
    assert (
        json.loads(storage.get(request.routing_state["output_object_key"]))["response"]["detail"]
        == detail
    )


@pytest.mark.parametrize("capacity", ["rows", "bytes"])
def test_local_capacity_falls_back_with_the_entire_request_before_claiming(
    db_session,
    project,
    admin_user,
    monkeypatch,
    model_actor,
    capacity,
):
    rows = (
        [{"value": "complete first"}, {"value": "complete second"}]
        if capacity == "rows"
        else [{"value": "complete context " * 3000}]
    )
    deployment, request, runner, capability, _, _ = _case(
        db_session,
        project,
        admin_user,
        monkeypatch,
        rows=rows,
    )
    if capacity == "bytes":
        capability.max_request_bytes = 1024
    runner_inference.record_capabilities(db_session, runner, [capability])
    monkeypatch.setattr(
        inference_routing.time,
        "sleep",
        lambda *args: pytest.fail("over-capacity request must not be queued locally"),
    )
    calls = []

    class Azure:
        def __init__(self, config):
            pass

        def predict(self, **kwargs):
            calls.append(kwargs["payload"]["rows"])
            return {
                "request_id": str(request.id),
                "deployment_id": str(deployment.id),
                "model_version_id": str(deployment.model_version_id),
                "predictions": [{"prediction": "complete"} for _ in rows],
                "telemetry": {},
            }, "whole-request"

    monkeypatch.setattr(inference, "AzureModelInferenceClient", Azure)
    result = inference.execute_inference(request.id)
    assert calls == [rows]
    assert result.telemetry["fallback_reason"] == "runner_busy"
    assert len(result.predictions) == len(rows)
