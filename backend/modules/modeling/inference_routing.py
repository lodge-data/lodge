"""Prefer an eligible tenant runner and fence pure inference before Azure fallback."""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from datetime import datetime, timedelta
from typing import Any, Literal, NoReturn

from sqlmodel import select

from backend.core.db import session as db_runtime
from backend.models.base import utcnow
from backend.models.modeling.lifecycle import ModelVersion
from backend.models.modeling.runners import ModelComputeRunner
from backend.models.modeling.serving import (
    ModelDeployment,
    ModelInferencePolicy,
    ModelInferenceRequest,
    ModelServingProfile,
)
from backend.modules.modeling.errors import ModelInferenceError
from backend.modules.modeling.managed_specs import canonical_hash, spec_for_version
from backend.modules.modeling.publication_access import deployment_publication
from backend.modules.modeling.runner_inference_contracts import InferenceIdentity
from backend.modules.modeling.serving_cost import policy_usage_cost, request_cost_ceiling
from backend.modules.modeling.serving_intents import inference_use_scope, require_serving_intent
from backend.modules.object_storage import get_object_storage

_PRESENCE_SECONDS = 15
_CLAIM_SECONDS = 5
_RUNTIME_KINDS: dict[
    str, Literal["lodge_m1_extractor", "lodge_m2_encoder", "lodge_m3_resolver"]
] = {
    "entity_extractor": "lodge_m1_extractor",
    "entity_encoder": "lodge_m2_encoder",
    "resolution_scorer": "lodge_m3_resolver",
}


def _error(code: str, message: str, status: int = 502) -> NoReturn:
    raise ModelInferenceError(code, message, status_code=status)


def _identity(session, request: ModelInferenceRequest) -> dict | None:
    version = session.get(ModelVersion, request.model_version_id)
    if version is None or version.runtime_kind != "approved_custom":
        return None
    spec = spec_for_version(version)
    return InferenceIdentity(
        runtime_kind=_RUNTIME_KINDS[spec.role],
        artifact_sha256=spec.artifact_sha256,
        runtime_identity_sha256=spec.runtime_identity_sha256,
        manifest_sha256=canonical_hash(spec.manifest),
        environment_sha256=canonical_hash(spec.environment_lock),
    ).model_dump()


def _availability(session, request: ModelInferenceRequest, identity: dict) -> str | None:
    now = utcnow()
    reasons = []
    runners = session.exec(
        select(ModelComputeRunner).where(
            ModelComputeRunner.tenant_id == request.tenant_id,
            ModelComputeRunner.enabled,
        )
    ).all()
    for runner in runners:
        state = runner.inference_state
        reported = state.get("reported_at")
        if not isinstance(reported, str) or datetime.fromisoformat(reported) < now - timedelta(
            seconds=_PRESENCE_SECONDS
        ):
            continue
        for capability in state.get("capabilities", []):
            if capability.get("identity") != identity:
                continue
            reason = capability.get("unavailable_reason")
            if reason == "identity_invalid":
                reasons.append("identity_invalid")
                continue
            if capability.get("available"):
                if request.row_count > capability.get(
                    "max_request_rows", 1
                ) or request.request_size_bytes > capability.get("max_request_bytes", 1_048_576):
                    reasons.append("busy")
                    continue
                return None
            reasons.append(reason)
    if "identity_invalid" in reasons:
        return "runner_identity_unavailable"
    return "runner_busy" if "busy" in reasons else "runner_offline"


def _tenant_compute_only(session, request: ModelInferenceRequest) -> bool:
    publication = deployment_publication(session, request.deployment_id)
    return publication is not None and publication.role in {"entity_extractor", "resolution_scorer"}


def _set_azure(session, request: ModelInferenceRequest, reason: str) -> None:
    if _tenant_compute_only(session, request):
        _error(
            "tenant_runner_unavailable",
            "The organization's model runner is unavailable; connect the model service and retry",
            409,
        )
    request.routing_state = {
        **request.routing_state,
        "phase": "azure",
        "route": "azure_container_apps",
        "fallback_reason": reason,
    }
    session.add(request)
    session.commit()


def try_runner_inference(request_id: uuid.UUID, deadline: datetime) -> dict[str, Any] | None:
    """Try pure local inference within a bounded share of the total request deadline."""
    with db_runtime.get_session() as session:
        request = session.exec(
            select(ModelInferenceRequest)
            .where(ModelInferenceRequest.id == request_id)
            .with_for_update()
        ).one()
        require_serving_intent(session, request, capability="model.infer")
        identity = _identity(session, request)
        request.routing_state = {"identity": identity} if identity else {}
        reason = _availability(session, request, identity) if identity else "runtime_not_local"
        if reason:
            _set_azure(session, request, reason)
            return None
        local_deadline = deadline
        if not _tenant_compute_only(session, request):
            local_deadline = min(
                deadline,
                utcnow()
                + timedelta(seconds=min(30, max(0, (deadline - utcnow()).total_seconds() / 4))),
            )
        request.routing_state = {
            "phase": "waiting",
            "route": "runner",
            "identity": identity,
            "deadline": local_deadline.isoformat(),
            "claim_deadline": min(
                local_deadline, utcnow() + timedelta(seconds=_CLAIM_SECONDS)
            ).isoformat(),
        }
        session.add(request)
        session.commit()
    while True:
        with db_runtime.get_session() as session:
            request = session.exec(
                select(ModelInferenceRequest)
                .where(ModelInferenceRequest.id == request_id)
                .with_for_update()
            ).one()
            state = request.routing_state
            now = utcnow()
            if request.status != "running":
                _error("inference_cancelled", "Inference is no longer running", 409)
            if state.get("phase") == "reported":
                payload = get_object_storage().get(state["output_object_key"])
                if hashlib.sha256(payload).hexdigest() != state["output_sha256"]:
                    _error(
                        "runner_output_corrupt", "Local inference output failed verification", 500
                    )
                response = json.loads(payload)
                if state["outcome"] != "succeeded" and response.get("code") in {
                    "runner_busy",
                    "runner_offline",
                    "runner_transport_timeout",
                }:
                    require_serving_intent(session, request, capability="model.infer")
                    _set_azure(session, request, response["code"])
                    return None
                if state["outcome"] != "succeeded":
                    if response.get("code") == "runner_response_rejected" and response.get(
                        "status"
                    ) in {400, 413, 422}:
                        provider_body = response.get("response")
                        detail = (
                            provider_body.get("detail") if isinstance(provider_body, dict) else None
                        )
                        if isinstance(detail, str):
                            _error("runner_input_rejected", detail, response["status"])
                    _error(
                        "runner_inference_failed",
                        "Local inference failed; full evidence was retained",
                    )
                return response
            if now >= datetime.fromisoformat(state["deadline"]) or (
                state.get("phase") == "claimed"
                and datetime.fromisoformat(state["lease_expires_at"]) <= now
            ):
                _set_azure(
                    session,
                    request,
                    "runner_timeout"
                    if now >= datetime.fromisoformat(state["deadline"])
                    else "runner_offline",
                )
                return None
            if state.get("phase") == "waiting" and now >= datetime.fromisoformat(
                state["claim_deadline"]
            ):
                require_serving_intent(session, request, capability="model.infer")
                _set_azure(session, request, "runner_offline")
                return None
        time.sleep(0.5)


def require_azure_fallback(request_id: uuid.UUID) -> None:
    """Recheck current authority, immutable model identity and budget after fencing local work."""
    with db_runtime.get_session() as session:
        request = session.exec(
            select(ModelInferenceRequest)
            .where(ModelInferenceRequest.id == request_id)
            .with_for_update()
        ).one()
        if request.status != "running" or request.routing_state.get("phase") != "azure":
            _error("inference_cancelled", "Inference is no longer running", 409)
        require_serving_intent(session, request, capability="model.infer")
        deployment = session.get(ModelDeployment, request.deployment_id)
        profile = (
            session.get(ModelServingProfile, deployment.serving_profile_id) if deployment else None
        )
        policy = (
            session.exec(
                select(ModelInferencePolicy)
                .where(ModelInferencePolicy.id == deployment.inference_policy_id)
                .with_for_update()
            ).one_or_none()
            if deployment
            else None
        )
        if (
            deployment is None
            or deployment.status != "ready"
            or deployment.model_version_id != request.model_version_id
            or profile is None
            or not profile.enabled
            or policy is None
            or not policy.enabled
            or str(profile.id) not in policy.allowed_profile_ids
            or deployment.region not in policy.allowed_regions
        ):
            _error(
                "inference_policy_unavailable",
                "Current serving policy no longer permits Azure inference",
                409,
            )
        identity = request.routing_state.get("identity")
        if identity is not None and _identity(session, request) != identity:
            _error(
                "inference_identity_changed",
                "Approved model identity changed during inference",
                409,
            )
        ceiling = request_cost_ceiling(profile)
        now = utcnow()
        if (
            ceiling > policy.per_request_limit_microusd
            or policy_usage_cost(
                session,
                policy=policy,
                deployment=deployment,
                month_start=datetime(now.year, now.month, 1, tzinfo=now.tzinfo),
            )
            + ceiling
            > policy.monthly_budget_microusd
        ):
            _error("inference_budget_exceeded", "Current Azure inference budget is exhausted", 409)
        request.routing_state = {
            **request.routing_state,
            "phase": "azure_started",
            "azure_started_at": utcnow().isoformat(),
        }
        session.add(request)
        session.flush()
        with inference_use_scope(session, request):
            session.commit()


def routing_fields(state: dict) -> dict:
    """The audit-facing routing facts in a request's ``routing_state``."""
    return {
        key: state[key]
        for key in ("route", "fallback_reason", "runner_id", "runner_name", "identity")
        if key in state
    }


def routing_metadata(request_id: uuid.UUID) -> dict:
    """Read a request's routing facts on a session of its own.

    Never call this while holding another session from the same pool: a
    caller that already holds the request row reads ``routing_fields`` from
    it instead, or it waits on a nested checkout while holding locks.
    """
    with db_runtime.get_session() as session:
        request = session.get(ModelInferenceRequest, request_id)
        if request is None:
            _error("inference_not_found", "Inference request not found", 404)
        return routing_fields(request.routing_state)
