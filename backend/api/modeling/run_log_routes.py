"""The console output of a self-hosted model run."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import PlainTextResponse

from backend.api.auth import get_current_user
from backend.api.deps import get_session
from backend.api.modeling.errors import ModelingRoute
from backend.api.modeling.routes import _model_or_404
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.modeling.lifecycle import ModelRun
from backend.modules.modeling.runner_leases import runner_state
from backend.modules.modeling.runner_protocol import RUN_LOG_NAME
from backend.modules.modeling.self_hosted_staging import run_output_key
from backend.modules.modeling.snapshot_access import require_run
from backend.modules.object_storage import (
    ObjectStorageError,
    get_object_storage,
    project_storage_scope,
)

router = APIRouter(tags=["models"], route_class=ModelingRoute)


@router.get("/model-runs/{run_id}/log", response_class=PlainTextResponse)
def get_model_run_log(
    run_id: uuid.UUID, user: AuthUser = Depends(get_current_user)
) -> PlainTextResponse:
    """What the model printed; a long log keeps its end and says so on its first line."""

    with get_session() as session:
        run = visible_scoped_row_or_none(session, ModelRun, run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Model run not found")
        _model_or_404(session, run.model_id, user, "model.read")
        require_run(session, run)
        uploaded = (runner_state(run).get("outputs") or {}).get(RUN_LOG_NAME)
        if uploaded is None:
            raise HTTPException(status_code=404, detail="This run has no log")
        key = run_output_key(run, RUN_LOG_NAME)
        tenant_id, project_id = run.tenant_id, run.project_id
    try:
        with project_storage_scope(tenant_id, project_id):
            payload = get_object_storage().get(key)
    except ObjectStorageError as exc:
        raise HTTPException(status_code=503, detail="The run log could not be read") from exc
    with get_session() as session:
        current = visible_scoped_row_or_none(session, ModelRun, run_id)
        if current is None:
            raise HTTPException(404, "Model run not found")
        require_run(session, current)
    return PlainTextResponse(payload.decode("utf-8", errors="replace"))


__all__ = ["router"]
