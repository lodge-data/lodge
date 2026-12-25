"""Governed live inference admission, complete evidence, telemetry, and cost accrual."""

from __future__ import annotations

import hashlib
import json
import math
import uuid
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any

import httpx
from fastapi import HTTPException
from sqlmodel import select

from backend.config import settings
from backend.core.db import session as db_session_runtime
from backend.models.base import utcnow
from backend.models.modeling.serving import (
    ModelDeployment,
    ModelInferenceRequest,
    ModelServingProfile,
)
from backend.modules.events import build_domain_event, publish_and_persist
from backend.modules.modeling.azure_container_apps import (
    AzureInferenceRequestError,
    AzureModelInferenceClient,
    AzureModelInferenceConfig,
)
from backend.modules.modeling.errors import ModelInferenceError as ModelInferenceError
from backend.modules.modeling.inference_admission import (
    InferenceAdmission as InferenceAdmission,
)
from backend.modules.modeling.inference_admission import (
    _canonical_json,
)
from backend.modules.modeling.inference_admission import (
    admit_inference as admit_inference,
)
from backend.modules.modeling.inference_metering import settle_inference_compute
from backend.modules.modeling.inference_response import (
    detached_profile_snapshot,
    detached_request_snapshot,
    require_inference_reader,
)
from backend.modules.modeling.inference_response import (
    read_saved_response as _request_response,
)
from backend.modules.modeling.inference_routing import (
    require_azure_fallback,
    routing_fields,
    routing_metadata,
    try_runner_inference,
)
from backend.modules.modeling.metrics import observe_inference
from backend.modules.modeling.publication_access import provider_response_identity
from backend.modules.modeling.serving_contracts import ModelInferenceRead
from backend.modules.modeling.serving_cost import (
    accrue_deployment_cost,
    accrued_request_cost,
)
from backend.modules.modeling.serving_intents import (
    require_serving_intent,
    seal_inference_result,
)
from backend.modules.modeling.shared_compute import shared_provider_ready
from backend.modules.object_storage import get_object_storage, project_storage_scope

#: Statuses the Azure Container Apps ingress returns when it has no serving
#: replica behind the app (or an empty-body HTTP 500 ingress drop).
MODEL_APP_UNAVAILABLE_STATUSES = frozenset({502, 503, 504})
MODEL_APP_UNAVAILABLE = "model_app_unavailable"


def execute_inference(request_id: uuid.UUID) -> ModelInferenceRead:
    """Invoke the authenticated model app without holding a database transaction.

    Input, output, and failure evidence live in the request's own storage
    scope, bound here so callers without an ambient tenant (a system
    administrator, a recovery worker) read and write the same keys.
    """

    with db_session_runtime.get_session() as session:
        owner = session.exec(
            select(ModelInferenceRequest.tenant_id, ModelInferenceRequest.project_id).where(
                ModelInferenceRequest.id == request_id
            )
        ).one_or_none()
    if owner is None:
        raise ModelInferenceError(
            "inference_not_found", "Inference request not found", status_code=404
        )
    with project_storage_scope(owner[0], owner[1]):
        try:
            return _execute_inference(request_id)
        except HTTPException as exc:
            detail: dict[str, Any] = exc.detail if isinstance(exc.detail, dict) else {}
            code = detail.get("code", "model_content_unavailable")
            message = detail.get("message", "The model or its original inputs are unavailable")
            with db_session_runtime.get_session() as session:
                request = session.get(ModelInferenceRequest, request_id)
                if request is not None and request.status == "admitted":
                    request.status = "failed"
                    request.completed_at = utcnow()
                    request.terminal_error_code = code
                    request.terminal_error_message = message
                    session.add(request)
                    session.commit()
            # It never reached the model, so it used no serving compute.
            settle_inference_compute(request_id, None, None, failed=True)
            raise ModelInferenceError(code, message, status_code=exc.status_code) from None


def _execute_inference(request_id: uuid.UUID) -> ModelInferenceRead:
    already_succeeded: ModelInferenceRequest | None = None
    with db_session_runtime.get_session() as session:
        request = session.exec(
            select(ModelInferenceRequest)
            .where(ModelInferenceRequest.id == request_id)
            .with_for_update()
        ).one_or_none()
        if request is None:
            raise ModelInferenceError(
                "inference_not_found", "Inference request not found", status_code=404
            )
        if request.status == "succeeded":
            already_succeeded = detached_request_snapshot(request)
        else:
            if request.status != "admitted":
                raise ModelInferenceError(
                    "inference_already_started",
                    "Inference request already started",
                    status_code=409,
                )
            deployment = session.get(ModelDeployment, request.deployment_id)
            if (
                deployment is None
                or deployment.status != "ready"
                or not deployment.provider_fqdn
                or not shared_provider_ready(session, deployment)
            ):
                raise ModelInferenceError(
                    "deployment_not_ready", "Live model deployment is not ready", status_code=409
                )
            profile = session.get(ModelServingProfile, deployment.serving_profile_id)
            if profile is None:
                raise ModelInferenceError(
                    "serving_profile_not_found", "Serving profile not found", status_code=409
                )
            require_serving_intent(session, request, capability="model.infer")
            input_payload = get_object_storage().get(request.input_object_key)
            require_serving_intent(session, request, capability="model.infer")
            if hashlib.sha256(input_payload).hexdigest() != request.input_sha256:
                raise ModelInferenceError(
                    "inference_input_corrupt",
                    "Inference input failed content verification",
                    status_code=500,
                )
            rows = json.loads(input_payload)["rows"]
            fqdn = deployment.provider_fqdn
            deployment_id = deployment.id
            version_id = deployment.model_version_id
            azure_deployment_id, azure_version_id = provider_response_identity(session, deployment)
            timeout_seconds = profile.request_timeout_seconds
            request.status = "running"
            request.started_at = utcnow()
            session.add(request)
            session.commit()
    if already_succeeded is not None:
        with db_session_runtime.get_session() as read_session:
            return _request_response(read_session, already_succeeded)
    started = utcnow()
    provider_output: bytes | None = None
    try:
        deadline = started + timedelta(seconds=timeout_seconds)
        response = try_runner_inference(request_id, deadline)
        if response is None:
            expected_deployment, expected_version = azure_deployment_id, azure_version_id
            require_azure_fallback(request_id)
            remaining = (deadline - utcnow()).total_seconds()
            if remaining <= 0:
                raise ModelInferenceError(
                    "inference_timeout", "Inference request deadline expired", status_code=504
                )
            client = AzureModelInferenceClient(AzureModelInferenceConfig.from_settings(settings))
            response, provider_request_id = client.predict(
                fqdn=fqdn,
                payload={
                    "request_id": str(request_id),
                    "deployment_id": str(azure_deployment_id),
                    "rows": rows,
                },
                timeout_seconds=remaining,
            )
        else:
            expected_deployment, expected_version = deployment_id, version_id
            provider_request_id = "runner:" + str(routing_metadata(request_id).get("runner_id", ""))
        provider_output = _canonical_json(response)
        if (
            response.get("request_id") != str(request_id)
            or response.get("deployment_id") != str(expected_deployment)
            or response.get("model_version_id") != str(expected_version)
            or not isinstance(response.get("predictions"), list)
            or len(response["predictions"]) != len(rows)
            or not all(isinstance(item, dict) for item in response["predictions"])
            or not isinstance(response.get("telemetry"), dict)
        ):
            raise ModelInferenceError(
                "inference_response_invalid",
                "Serving response does not match the admitted inference request",
                status_code=502,
            )
        json.dumps(response, allow_nan=False)
        routing = routing_metadata(request_id)
        response["telemetry"] = {
            **response["telemetry"],
            **{
                key: routing[key]
                for key in ("route", "fallback_reason", "runner_name")
                if key in routing
            },
        }
        output_bytes = _canonical_json(response)
    except AzureInferenceRequestError as exc:
        unavailable = exc.status_code in MODEL_APP_UNAVAILABLE_STATUSES or (
            exc.status_code == 500 and not exc.response_body.strip()
        )
        code = MODEL_APP_UNAVAILABLE if unavailable else "azure_inference_failed"
        _record_failure(request_id, code, exc.response_body, started)
        require_inference_reader(request_id)
        raise ModelInferenceError(code, str(exc), status_code=503 if unavailable else 502) from exc
    except httpx.TransportError as exc:
        # Only the Azure client speaks HTTP here: the connection was refused,
        # dropped, or ran out the request deadline without an answer.
        _record_failure(
            request_id, MODEL_APP_UNAVAILABLE, _canonical_json({"error": str(exc)}), started
        )
        require_inference_reader(request_id)
        raise ModelInferenceError(
            MODEL_APP_UNAVAILABLE,
            f"Azure live inference did not answer ({type(exc).__name__})",
            status_code=503,
        ) from exc
    except Exception as exc:
        _record_failure(
            request_id,
            "inference_failed",
            provider_output
            if provider_output is not None
            else _canonical_json({"error": str(exc)}),
            started,
        )
        require_inference_reader(request_id)
        if isinstance(exc, ModelInferenceError):
            raise
        raise ModelInferenceError("inference_failed", str(exc), status_code=502) from exc
    completed = utcnow()
    latency_ms = max(1, int((completed - started).total_seconds() * 1000))
    output_hash = hashlib.sha256(output_bytes).hexdigest()
    output_key = f"models/inference/{request_id}/output-{output_hash}.json"
    get_object_storage().put(output_key, output_bytes, content_type="application/json")
    with db_session_runtime.get_session() as session:
        request = session.exec(
            select(ModelInferenceRequest)
            .where(ModelInferenceRequest.id == request_id)
            .with_for_update()
        ).one_or_none()
        if request is None:
            raise ModelInferenceError(
                "inference_not_found", "Inference request not found", status_code=500
            )
        deployment = session.get(ModelDeployment, request.deployment_id)
        profile = (
            session.get(ModelServingProfile, deployment.serving_profile_id)
            if deployment is not None
            else None
        )
        if deployment is None or profile is None:
            raise ModelInferenceError(
                "inference_state_missing", "Inference deployment state disappeared", status_code=500
            )
        telemetry = response["telemetry"]
        cost = _route_cost(request, profile, completed, latency_ms, telemetry=telemetry)
        settled_profile = detached_profile_snapshot(profile)
        cancelled = request.status != "running"
        if cancelled:
            request.routing_state = {
                **request.routing_state,
                "late_output_object_key": output_key,
                "late_output_sha256": output_hash,
            }
            request.accrued_cost_microusd = cost
            session.add(request)
            accrue_deployment_cost(session, deployment, cost)
            session.commit()
        else:
            request.status = "succeeded"
            request.output_object_key = output_key
            request.output_sha256 = output_hash
            request.output_size_bytes = len(output_bytes)
            request.provider_request_id = provider_request_id
            request.latency_ms = latency_ms
            request.model_inference_ms = float(telemetry.get("inference_ms") or 0)
            request.model_load_ms = float(telemetry.get("model_load_ms") or 0)
            request.cold_start = bool(telemetry.get("cold_start"))
            request.accrued_cost_microusd = cost
            request.completed_at = completed
            accrue_deployment_cost(session, deployment, cost)
            observe_inference(
                outcome="succeeded",
                latency_ms=latency_ms,
                accrued_cost_microusd=cost,
                cold_start=request.cold_start,
            )
            session.add(request)
            seal_inference_result(session, request)
            publish_and_persist(
                session,
                build_domain_event(
                    "model.inference.succeeded",
                    actor_id=request.requested_by,
                    asset_kind="model",
                    asset_id=request.model_id,
                    project_id=request.project_id,
                    tenant_id=request.tenant_id,
                    payload={
                        "deployment_id": str(deployment.id),
                        "request_id": str(request.id),
                        "model_version_id": str(request.model_version_id),
                        "row_count": request.row_count,
                        "input_sha256": request.input_sha256,
                        "output_sha256": output_hash,
                        "latency_ms": latency_ms,
                        "cold_start": request.cold_start,
                        "accrued_cost_microusd": cost,
                        # From the row this session already holds: a nested
                        # checkout here waits on the pool while this transaction
                        # holds the request and deployment rows, which every
                        # concurrent admission of the same deployment needs.
                        **routing_fields(request.routing_state),
                    },
                ),
            )
            saved_request = detached_request_snapshot(request)
            session.commit()
    if cancelled:
        settle_inference_compute(request_id, settled_profile, latency_ms, failed=True)
        raise ModelInferenceError("inference_cancelled", "Inference was cancelled", status_code=409)
    settle_inference_compute(request_id, settled_profile, latency_ms, failed=False)
    # Release the completion writer session before reading the saved response so
    # ``require_serving_intent``'s fresh reader never nests behind an expired
    # ORM refresh on a small worker pool.
    with db_session_runtime.get_session() as read_session:
        return _request_response(read_session, saved_request)


def _record_failure(
    request_id: uuid.UUID,
    code: str,
    evidence: bytes,
    started: datetime,
) -> None:
    completed = utcnow()
    evidence_hash = hashlib.sha256(evidence).hexdigest()
    evidence_key = f"models/inference/{request_id}/failure-{evidence_hash}.bin"
    get_object_storage().put(evidence_key, evidence, content_type="application/octet-stream")
    with db_session_runtime.get_session() as session:
        request = session.exec(
            select(ModelInferenceRequest)
            .where(ModelInferenceRequest.id == request_id)
            .with_for_update()
        ).one_or_none()
        if request is None:
            return
        deployment = session.get(ModelDeployment, request.deployment_id)
        profile = (
            session.get(ModelServingProfile, deployment.serving_profile_id)
            if deployment is not None
            else None
        )
        latency_ms = max(1, int((completed - started).total_seconds() * 1000))
        cost = _route_cost(request, profile, completed, latency_ms) if profile is not None else 0
        settled_profile = detached_profile_snapshot(profile)
        if request.status not in {"admitted", "running"}:
            request.routing_state = {
                **request.routing_state,
                "late_failure_object_key": evidence_key,
                "late_failure_sha256": evidence_hash,
            }
            additional_cost = max(0, cost - request.accrued_cost_microusd)
            request.accrued_cost_microusd += additional_cost
            session.add(request)
            if deployment is not None:
                accrue_deployment_cost(session, deployment, additional_cost)
            session.commit()
        else:
            request.status = "failed"
            request.output_object_key = evidence_key
            request.output_sha256 = evidence_hash
            request.output_size_bytes = len(evidence)
            request.latency_ms = latency_ms
            request.accrued_cost_microusd = cost
            request.completed_at = completed
            request.terminal_error_code = code
            request.terminal_error_message = evidence.decode("utf-8", errors="replace")
            session.add(request)
            if deployment is not None:
                accrue_deployment_cost(session, deployment, cost)
            observe_inference(
                outcome="failed",
                latency_ms=latency_ms,
                accrued_cost_microusd=cost,
                cold_start=None,
            )
            publish_and_persist(
                session,
                build_domain_event(
                    "model.inference.failed",
                    actor_id=request.requested_by,
                    asset_kind="model",
                    asset_id=request.model_id,
                    project_id=request.project_id,
                    tenant_id=request.tenant_id,
                    payload={
                        "deployment_id": str(request.deployment_id),
                        "request_id": str(request.id),
                        "input_sha256": request.input_sha256,
                        "failure_sha256": evidence_hash,
                        "latency_ms": latency_ms,
                        "accrued_cost_microusd": cost,
                    },
                ),
            )
            session.commit()
    settle_inference_compute(request_id, settled_profile, latency_ms, failed=True)


def _positive_ms(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(parsed) or parsed <= 0:
        return None
    return parsed


def _billed_compute_ms(wall_ms: int, telemetry: Mapping[str, Any] | None) -> int:
    """Measure container GPU compute time so queued concurrent requests do not multiply cost.

    A single-replica serving container executes requests serially while policy
    concurrency queues up to ``max_concurrent_requests`` callers. Billing each
    caller's full HTTP queue-wait latency multiplies a single GPU's hourly rate
    by the queue depth. Prefer container-reported ``inference_ms`` (plus
    ``model_load_ms`` on the request that actually paid a cold start), bounded
    by wall-clock time; fall back to wall-clock time when telemetry is absent.
    """
    bounded_wall = max(1, wall_ms)
    if not isinstance(telemetry, Mapping):
        return bounded_wall
    inference_ms = _positive_ms(telemetry.get("inference_ms"))
    if inference_ms is None:
        return bounded_wall
    total_ms = inference_ms
    if telemetry.get("cold_start") is True:
        load_ms = _positive_ms(telemetry.get("model_load_ms"))
        if load_ms is not None:
            total_ms += load_ms
    return min(bounded_wall, max(1, math.ceil(total_ms)))


def _route_cost(
    request,
    profile,
    completed: datetime,
    latency_ms: int,
    *,
    telemetry: Mapping[str, Any] | None = None,
) -> int:
    state = request.routing_state
    if state and not state.get("azure_started_at"):
        return 0
    wall_ms = latency_ms
    if state.get("azure_started_at"):
        wall_ms = max(
            1,
            int(
                (completed - datetime.fromisoformat(state["azure_started_at"])).total_seconds()
                * 1000
            ),
        )
    billed_ms = _billed_compute_ms(wall_ms, telemetry)
    return accrued_request_cost(profile, billed_ms)
