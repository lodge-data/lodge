"""Frozen model decisions are readable only with their original input authority."""

import uuid

from fastapi import HTTPException
from sqlmodel import Session

from backend.models.modeling.serving import ModelInferenceRequest
from backend.modules.modeling.serving_intents import operation_request_ids, require_serving_intent


def unreadable_model_results(session: Session, runs) -> set[uuid.UUID]:
    if not runs:
        return set()
    requests = operation_request_ids(session, runs)
    unreadable = {run.id for run in runs if (run.result or {}).get("adapter") == "model_inference"}
    for run in runs:
        if str(run.id) not in requests:
            continue
        request = session.get(ModelInferenceRequest, uuid.UUID(requests[str(run.id)]))
        if (
            request is None
            or request.project_id != run.project_id
            or request.tenant_id != run.tenant_id
            or request.project_branch_id != run.project_branch_id
        ):
            unreadable.add(run.id)
            continue
        try:
            require_serving_intent(session, request)
        except HTTPException as exc:
            if exc.status_code not in {403, 404, 409}:
                raise
            unreadable.add(run.id)
        else:
            unreadable.discard(run.id)
    return unreadable
