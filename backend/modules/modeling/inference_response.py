"""Disclose complete stored inference bytes only to a current admitted reader."""

import hashlib
import json
import uuid

from fastapi import HTTPException

from backend.core.db import session as db_session_runtime
from backend.models.modeling.serving import ModelInferenceRequest, ModelServingProfile
from backend.modules.modeling.serving_contracts import ModelInferenceRead
from backend.modules.modeling.serving_intents import require_serving_intent
from backend.modules.object_storage import get_object_storage, project_storage_scope


def detached_request_snapshot(request: ModelInferenceRequest) -> ModelInferenceRequest:
    """Copy persisted request fields so post-commit reads hold no writer session."""
    return ModelInferenceRequest.model_validate(request, from_attributes=True)


def detached_profile_snapshot(
    profile: ModelServingProfile | None,
) -> ModelServingProfile | None:
    """Copy serving profile fields so post-commit metering holds no writer session."""
    if profile is None:
        return None
    return ModelServingProfile.model_validate(profile, from_attributes=True)


def require_inference_reader(request_id: uuid.UUID) -> None:
    """Check current access after persisting a provider's complete failure evidence."""
    with db_session_runtime.get_session() as session:
        request = session.get(ModelInferenceRequest, request_id)
        if request is None:
            raise HTTPException(404, "Inference request not found")
        detached = detached_request_snapshot(request)
    with db_session_runtime.get_session() as read_session:
        require_serving_intent(read_session, detached)


def read_saved_response(session, request: ModelInferenceRequest) -> ModelInferenceRead:
    require_serving_intent(session, request)
    response = _read_payload(request)
    # Storage calls outlive the reader transaction; revocation must win before
    # its complete bytes are disclosed to the current viewer.
    require_serving_intent(session, request)
    return response


def _read_payload(request: ModelInferenceRequest) -> ModelInferenceRead:
    from backend.modules.modeling.inference import ModelInferenceError

    if request.status != "succeeded" or request.output_object_key is None:
        raise ModelInferenceError(
            "inference_not_complete", "Inference request is not complete", status_code=409
        )
    with project_storage_scope(request.tenant_id, request.project_id):
        payload = get_object_storage().get(request.output_object_key)
    if hashlib.sha256(payload).hexdigest() != request.output_sha256:
        raise ModelInferenceError(
            "inference_evidence_corrupt",
            "Stored inference output failed content verification",
            status_code=500,
        )
    try:
        value = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise ModelInferenceError(
            "inference_evidence_invalid", "Stored inference output is invalid", status_code=500
        ) from exc
    if not isinstance(value, dict):
        raise ModelInferenceError(
            "inference_evidence_invalid", "Stored inference output is invalid", status_code=500
        )
    predictions = value.get("predictions")
    telemetry = value.get("telemetry")
    if not isinstance(predictions, list) or not isinstance(telemetry, dict):
        raise ModelInferenceError(
            "inference_evidence_invalid",
            "Stored inference output omits predictions or telemetry",
            status_code=500,
        )
    return ModelInferenceRead(
        request_id=request.id,
        deployment_id=request.deployment_id,
        model_version_id=request.model_version_id,
        status=request.status,
        predictions=predictions,
        telemetry=telemetry,
        accrued_cost_microusd=request.accrued_cost_microusd,
        input_sha256=request.input_sha256,
        output_sha256=request.output_sha256 or "",
    )
