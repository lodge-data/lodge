"""Governed live inference admission, complete evidence, telemetry, and cost accrual."""

from __future__ import annotations

import copy
import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import owned_by_clause
from backend.models.base import utcnow
from backend.models.modeling.serving import (
    ModelDeployment,
    ModelInferencePolicy,
    ModelInferenceRequest,
    ModelServingProfile,
)
from backend.modules.modeling.errors import ModelInferenceError
from backend.modules.modeling.inference_metering import reserve_inference_compute
from backend.modules.modeling.inference_response import (
    read_saved_response as _request_response,
)
from backend.modules.modeling.serving_contracts import ModelInferenceRead
from backend.modules.modeling.serving_cost import (
    policy_request_counts,
    policy_usage_cost,
    request_cost_ceiling,
)
from backend.modules.modeling.serving_intents import (
    deployment_usable,
    inference_actor,
    register_intent,
    require_serving_intent,
)
from backend.modules.modeling.shared_compute import shared_provider_ready
from backend.modules.object_storage import get_object_storage, project_storage_scope


@dataclass(frozen=True)
class InferenceAdmission:
    request_id: uuid.UUID
    replay: ModelInferenceRead | None = None


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def admit_inference(
    session: Session,
    *,
    deployment_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    idempotency_key: str,
    rows: list[dict[str, Any]],
    source_refs: list[dict] | None = None,
    output_targets: list[dict] | None = None,
    operation_run_id: uuid.UUID | None = None,
) -> InferenceAdmission:
    """Lock policy state, enforce every quota, and persist complete input evidence."""

    actor_id = inference_actor(actor_id)
    branch_id = current_project_branch_id()
    deployment = session.exec(
        select(ModelDeployment).where(ModelDeployment.id == deployment_id).with_for_update()
    ).one_or_none()
    if deployment is None or not deployment_usable(session, deployment, branch_id):
        raise ModelInferenceError("deployment_not_found", "Deployment not found", status_code=404)
    if (
        deployment.status != "ready"
        or not deployment.provider_fqdn
        or not shared_provider_ready(session, deployment)
    ):
        raise ModelInferenceError(
            "deployment_not_ready", "Live model deployment is not ready", status_code=409
        )
    require_serving_intent(session, deployment, capability="model.infer")
    source_refs = copy.deepcopy(source_refs)
    inputs: dict[str, Any] = {"rows": rows}
    if source_refs is not None:
        inputs["source_refs"] = source_refs
    input_payload = _canonical_json(inputs)
    input_hash = hashlib.sha256(input_payload).hexdigest()
    existing = session.exec(
        select(ModelInferenceRequest).where(
            ModelInferenceRequest.deployment_id == deployment.id,
            ModelInferenceRequest.idempotency_key == idempotency_key,
            # Each scope keys its own requests; a branch never replays Main's.
            owned_by_clause(ModelInferenceRequest, branch_id),
        )
    ).one_or_none()
    if existing is not None:
        # Older requests hashed rows alone. Their first admission still wins;
        # replay checks that original intent and cannot attest newly supplied refs.
        legacy_hash = hashlib.sha256(_canonical_json({"rows": rows})).hexdigest()
        if existing.input_sha256 not in {input_hash, legacy_hash}:
            raise ModelInferenceError(
                "idempotency_conflict",
                "Idempotency key was already used with different inference inputs",
                status_code=409,
            )
        if existing.status == "succeeded":
            return InferenceAdmission(existing.id, _request_response(session, existing))
        raise ModelInferenceError(
            "inference_already_started",
            "An inference request with this idempotency key already started",
            status_code=409,
        )
    profile = session.get(ModelServingProfile, deployment.serving_profile_id)
    policy = session.exec(
        select(ModelInferencePolicy)
        .where(ModelInferencePolicy.id == deployment.inference_policy_id)
        .with_for_update()
    ).one_or_none()
    if profile is None or not profile.enabled or policy is None or not policy.enabled:
        raise ModelInferenceError(
            "inference_policy_unavailable",
            "Serving profile or inference policy is no longer enabled",
            status_code=409,
        )
    if len(rows) > profile.max_request_rows or len(input_payload) > profile.max_request_bytes:
        raise ModelInferenceError(
            "inference_payload_limit",
            "Inference rows exceed the serving profile's row or byte limit",
            status_code=413,
        )
    now = utcnow()
    counts = policy_request_counts(
        session,
        tenant_id=deployment.tenant_id,
        project_id=policy.project_id,
        now=now,
    )
    if counts.active >= policy.max_concurrent_requests:
        raise ModelInferenceError(
            "inference_concurrency_exceeded",
            "Live inference concurrency quota is exhausted",
            status_code=429,
        )
    if counts.last_minute >= policy.max_requests_per_minute:
        raise ModelInferenceError(
            "inference_rate_exceeded", "Live inference rate limit is exhausted", status_code=429
        )
    if counts.today >= policy.max_requests_per_day:
        raise ModelInferenceError(
            "inference_daily_exceeded", "Live inference daily quota is exhausted", status_code=429
        )
    ceiling = request_cost_ceiling(profile)
    if ceiling > policy.per_request_limit_microusd:
        raise ModelInferenceError(
            "inference_request_budget_exceeded",
            "Serving profile request ceiling exceeds the policy limit",
            status_code=409,
        )
    month_start = datetime(now.year, now.month, 1, tzinfo=timezone.utc)
    if (
        policy_usage_cost(
            session,
            policy=policy,
            deployment=deployment,
            month_start=month_start,
        )
        + ceiling
        > policy.monthly_budget_microusd
    ):
        raise ModelInferenceError(
            "inference_monthly_budget_exceeded",
            "Live inference monthly budget is exhausted",
            status_code=409,
        )
    request_id = uuid.uuid4()
    input_key = f"models/inference/{request_id}/input-{input_hash}.json"
    request = ModelInferenceRequest(
        id=request_id,
        tenant_id=deployment.tenant_id,
        deployment_id=deployment.id,
        project_id=deployment.project_id,
        project_branch_id=branch_id,
        model_id=deployment.model_id,
        model_version_id=deployment.model_version_id,
        requested_by=actor_id,
        idempotency_key=idempotency_key,
        status="admitted",
        row_count=len(rows),
        request_size_bytes=len(input_payload),
        input_object_key=input_key,
        input_sha256=input_hash,
    )
    session.add(request)
    try:
        session.flush()
    except IntegrityError as exc:
        raise ModelInferenceError(
            "idempotency_conflict", "Inference idempotency key raced", status_code=409
        ) from exc
    reserve_inference_compute(request, profile)
    register_intent(
        session,
        request,
        sources=source_refs or [],
        targets=output_targets or [],
        operation_run_id=operation_run_id,
    )
    with project_storage_scope(deployment.tenant_id, deployment.project_id):
        get_object_storage().put(input_key, input_payload, content_type="application/json")
    return InferenceAdmission(request.id)
