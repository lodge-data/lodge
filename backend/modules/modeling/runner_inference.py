"""Tenant-bound inference claims using the existing runner identity and leases."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable
from datetime import datetime

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.base import utcnow
from backend.models.modeling.runners import ModelComputeRunner
from backend.models.modeling.serving import ModelInferenceRequest
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.actor_access import actor_reader
from backend.modules.modeling.inference_admission import _canonical_json
from backend.modules.modeling.runner_inference_contracts import (
    RunnerInferenceCapability,
    RunnerInferenceClaim,
    RunnerInferenceCompletion,
)
from backend.modules.modeling.runner_leases import holds_lease, new_lease, renewed_expiry
from backend.modules.modeling.runner_protocol import RunnerIdentity, RunnerProtocolError
from backend.modules.modeling.serving_intents import inference_use_scope, require_serving_intent
from backend.modules.object_storage import get_object_storage, project_storage_scope


def record_capabilities(
    session: Session, runner: RunnerIdentity, capabilities: list[RunnerInferenceCapability]
) -> None:
    row = session.get(ModelComputeRunner, runner.id)
    if row is None or row.tenant_id != runner.tenant_id or not row.enabled:
        raise RunnerProtocolError("runner_unavailable", "Runner is no longer enabled")
    if not capabilities and not row.inference_state:
        return
    row.inference_state = {
        "reported_at": utcnow().isoformat(),
        "capabilities": [item.model_dump(mode="json") for item in capabilities],
    }
    session.add(row)
    session.commit()


def inference_branch(session_factory: Callable, request_id: uuid.UUID) -> uuid.UUID | None:
    with session_factory() as session:
        return session.exec(
            select(ModelInferenceRequest.project_branch_id)
            .where(ModelInferenceRequest.id == request_id)
            .execution_options(include_all_project_branches=True)
        ).one_or_none()


def _reader(session: Session, request: ModelInferenceRequest) -> None:
    project = session.get(Project, request.project_id)
    if project is None or request.requested_by is None:
        raise RunnerProtocolError(
            "inference_unavailable", "Inference is unavailable", status_code=403
        )
    with actor_reader(session, project, request.requested_by) as reader:
        require_serving_intent(reader, request, capability="model.infer")


def claim_inference(
    session_factory: Callable,
    runner: RunnerIdentity,
    capabilities: list[RunnerInferenceCapability],
) -> RunnerInferenceClaim | None:
    available = [item for item in capabilities if item.available]
    if not available:
        return None
    with session_factory() as session:
        candidates = session.exec(
            select(ModelInferenceRequest.id, ModelInferenceRequest.project_branch_id)
            .where(
                ModelInferenceRequest.tenant_id == runner.tenant_id,
                ModelInferenceRequest.status == "running",
                col(ModelInferenceRequest.routing_state)["phase"].astext == "waiting",
            )
            .order_by(col(ModelInferenceRequest.created_at))
            .limit(10)
            .execution_options(include_all_project_branches=True)
        ).all()
    for request_id, branch in candidates:
        with selected_branch_scope(branch), session_factory() as session:
            request = session.exec(
                select(ModelInferenceRequest)
                .where(ModelInferenceRequest.id == request_id)
                .with_for_update(skip_locked=True)
                .execution_options(populate_existing=True)
            ).one_or_none()
            state = dict(request.routing_state) if request else {}
            now = utcnow()
            if (
                request is None
                or request.tenant_id != runner.tenant_id
                or request.status != "running"
                or state.get("phase") != "waiting"
                or not any(
                    item.identity.model_dump() == state.get("identity")
                    and request.row_count <= item.max_request_rows
                    and request.request_size_bytes <= item.max_request_bytes
                    for item in available
                )
                or datetime.fromisoformat(state["claim_deadline"]) <= now
            ):
                continue
            _reader(session, request)
            with project_storage_scope(request.tenant_id, request.project_id):
                payload = get_object_storage().get(request.input_object_key)
            if hashlib.sha256(payload).hexdigest() != request.input_sha256:
                raise RunnerProtocolError(
                    "inference_input_corrupt", "Inference input failed verification"
                )
            rows = json.loads(payload)["rows"]
            wire_hash = hashlib.sha256(_canonical_json({"rows": rows})).hexdigest()
            now = utcnow()
            if now >= datetime.fromisoformat(
                state["claim_deadline"]
            ) or now >= datetime.fromisoformat(state["deadline"]):
                continue
            token, digest, expires = new_lease(now)
            deadline = datetime.fromisoformat(state["deadline"])
            expires = min(expires, deadline)
            request.routing_state = {
                **state,
                "phase": "claimed",
                "route": "runner",
                "runner_id": str(runner.id),
                "runner_name": runner.name,
                "lease_token_sha256": digest,
                "lease_expires_at": expires.isoformat(),
                "claimed_at": now.isoformat(),
                "claimed_input_sha256": wire_hash,
            }
            session.add(request)
            session.flush()
            project = session.get(Project, request.project_id)
            if project is None or request.requested_by is None:
                raise RunnerProtocolError(
                    "inference_unavailable", "Inference is unavailable", status_code=403
                )
            with actor_reader(session, project, request.requested_by):
                with inference_use_scope(session, request):
                    session.commit()
            return RunnerInferenceClaim(
                request_id=request.id,
                deployment_id=request.deployment_id,
                model_version_id=request.model_version_id,
                lease_token=token,
                lease_expires_at=expires,
                deadline=deadline,
                identity=state["identity"],
                input_sha256=wire_hash,
                rows=rows,
            )
    return None


def _owned(
    session: Session, runner: RunnerIdentity, request_id: uuid.UUID, token: str
) -> ModelInferenceRequest:
    request = session.exec(
        select(ModelInferenceRequest)
        .where(ModelInferenceRequest.id == request_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one_or_none()
    if request is None or request.tenant_id != runner.tenant_id:
        raise RunnerProtocolError("inference_not_found", "Inference not found", status_code=404)
    state = request.routing_state
    if (
        request.status != "running"
        or state.get("phase") not in {"claimed", "reported"}
        or not holds_lease(state, runner.id, token)
        or datetime.fromisoformat(state["deadline"]) <= utcnow()
        or datetime.fromisoformat(state["lease_expires_at"]) <= utcnow()
    ):
        raise RunnerProtocolError("lease_lost", "This runner no longer holds the inference lease")
    return request


def heartbeat_inference(
    session: Session, runner: RunnerIdentity, request_id: uuid.UUID, token: str
) -> datetime:
    request = _owned(session, runner, request_id, token)
    _reader(session, request)
    state = request.routing_state
    expires = min(renewed_expiry(utcnow()), datetime.fromisoformat(state["deadline"]))
    request.routing_state = {**state, "lease_expires_at": expires.isoformat()}
    session.add(request)
    session.commit()
    return expires


def complete_inference(
    session: Session,
    runner: RunnerIdentity,
    request_id: uuid.UUID,
    body: RunnerInferenceCompletion,
) -> None:
    request = _owned(session, runner, request_id, body.lease_token)
    state = request.routing_state
    response = body.response
    outcome = body.outcome
    if (
        body.input_sha256 != state.get("claimed_input_sha256", request.input_sha256)
        or body.identity.model_dump() != state["identity"]
    ):
        outcome = "failed"
        response = {
            "code": "runner_identity_mismatch",
            "reported_identity": body.identity.model_dump(),
            "reported_input_sha256": body.input_sha256,
            "provider_response": body.response,
        }
    payload = json.dumps(
        response, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode()
    digest = hashlib.sha256(payload).hexdigest()
    if state["phase"] == "reported":
        if state.get("output_sha256") != digest or state.get("outcome") != outcome:
            raise RunnerProtocolError(
                "inference_already_reported", "Inference already has another result"
            )
        return
    key = f"models/inference/{request.id}/runner-{digest}.json"
    with project_storage_scope(request.tenant_id, request.project_id):
        get_object_storage().put(key, payload, content_type="application/json")
    # Full provider bytes are retained before validation or current-reader disclosure.
    request.routing_state = {
        **state,
        "phase": "reported",
        "outcome": outcome,
        "output_object_key": key,
        "output_sha256": digest,
        "output_size_bytes": len(payload),
    }
    session.add(request)
    session.commit()
