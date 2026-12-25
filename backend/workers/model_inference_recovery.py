"""Recovery actors for live inference interrupted at the API boundary."""

from __future__ import annotations

import hashlib
import logging
import uuid
from functools import wraps
from typing import Any

import dramatiq
from sqlmodel import select

import backend.workers.runtime as runtime
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.base import utcnow
from backend.models.modeling.serving import ModelInferenceRequest
from backend.modules.modeling.inference import ModelInferenceError, execute_inference
from backend.modules.object_storage import get_object_storage, project_storage_scope

logger = logging.getLogger(__name__)


def _parse_request_id(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(value)
    except (TypeError, ValueError):
        logger.warning("Rejected model inference recovery message with invalid id %r", value)
        return None


def _with_model_inference_branch(function: Any) -> Any:
    """Discover the inference checkout before recovery reads or writes evidence."""

    @wraps(function)
    def scoped(request_id: str) -> None:
        parsed = _parse_request_id(request_id)
        if parsed is None:
            return
        with runtime.get_session() as session:
            branch_id = session.exec(
                select(ModelInferenceRequest.project_branch_id)
                .where(ModelInferenceRequest.id == parsed)
                .execution_options(include_all_project_branches=True)
            ).one_or_none()
        with selected_branch_scope(branch_id):
            function(request_id)

    return scoped


@dramatiq.actor(queue_name="modeling", max_retries=0, time_limit=360_000)
@_with_model_inference_branch
def recover_admitted_inference(request_id: str) -> None:
    """Execute a request that committed admission but never began its provider call."""

    parsed = _parse_request_id(request_id)
    if parsed is None:
        return
    try:
        execute_inference(parsed)
    except ModelInferenceError:
        logger.exception("Recovered model inference %s failed", parsed)


@dramatiq.actor(queue_name="modeling", max_retries=0, time_limit=120_000)
@_with_model_inference_branch
def fail_abandoned_inference(request_id: str) -> None:
    """Fail unknown-outcome requests without risking a duplicate provider call."""

    parsed = _parse_request_id(request_id)
    if parsed is None:
        return
    with runtime.get_session() as session:
        owner = session.exec(
            select(
                ModelInferenceRequest.tenant_id,
                ModelInferenceRequest.project_id,
                ModelInferenceRequest.status,
            ).where(ModelInferenceRequest.id == parsed)
        ).one_or_none()
    if owner is None or owner[2] != "running":
        return
    evidence = (
        b"Lodge lost the API execution context after the provider call began; "
        b"the request outcome is unknown and was not retried."
    )
    evidence_hash = hashlib.sha256(evidence).hexdigest()
    evidence_key = f"models/inference/{parsed}/failure-{evidence_hash}.txt"
    with project_storage_scope(owner[0], owner[1]):
        get_object_storage().put(evidence_key, evidence, content_type="text/plain")
    with runtime.get_session() as session:
        request = session.get(ModelInferenceRequest, parsed)
        if request is None or request.status != "running":
            return
        request.status = "failed"
        request.output_object_key = evidence_key
        request.output_sha256 = evidence_hash
        request.output_size_bytes = len(evidence)
        request.completed_at = utcnow()
        request.terminal_error_code = "inference_execution_interrupted"
        request.terminal_error_message = evidence.decode("utf-8")
        session.add(request)
        session.commit()


def enqueue_admitted_inference_recovery(request_id: uuid.UUID) -> None:
    recover_admitted_inference.send(str(request_id))


def enqueue_abandoned_inference_failure(request_id: uuid.UUID) -> None:
    fail_abandoned_inference.send(str(request_id))


__all__ = [
    "enqueue_abandoned_inference_failure",
    "enqueue_admitted_inference_recovery",
    "fail_abandoned_inference",
    "recover_admitted_inference",
]
