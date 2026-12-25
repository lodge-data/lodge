"""Graph and run-preview read routes for managed-pipeline admin APIs."""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session
from backend.api.managed_pipelines.contracts import (
    ManagedPipelineGraphResponse,
    ManagedPipelineRunPreviewRequest,
    ManagedPipelineRunPreviewResponse,
)
from backend.api.managed_pipelines.helpers import (
    _graph_read,
    _load_definition_project,
    _preview_read,
    _to_http_error,
)
from backend.core.auth.base import AuthUser
from backend.modules.managed_pipelines import (
    ManagedPipelineNotFoundError,
    ManagedPipelineValidationError,
    build_pipeline_graph,
    preview_pipeline_run,
)

router = APIRouter()


@router.get(
    "/definitions/{definition_id}/graph",
    response_model=ManagedPipelineGraphResponse,
)
def get_definition_graph(
    definition_id: uuid.UUID,
    view: Literal["full", "canvas"] = "full",
    user: AuthUser = Depends(require_tenant_capability("tenant.pipeline.manage")),
) -> ManagedPipelineGraphResponse:
    """Read the governed DAG, lineage, trigger, and sensor graph for one definition."""

    with get_session() as session:
        project, definition = _load_definition_project(session, definition_id, user)
        try:
            graph = build_pipeline_graph(
                session,
                project=project,
                definition=definition,
                view=view,
            )
        except (ManagedPipelineValidationError, ManagedPipelineNotFoundError) as exc:
            raise _to_http_error(exc) from exc
        return _graph_read(graph)


@router.post(
    "/definitions/{definition_id}/run-preview",
    response_model=ManagedPipelineRunPreviewResponse,
)
def preview_definition_run(
    definition_id: uuid.UUID,
    body: ManagedPipelineRunPreviewRequest | None = None,
    user: AuthUser = Depends(require_tenant_capability("tenant.pipeline.manage")),
) -> ManagedPipelineRunPreviewResponse:
    """Explain which pipeline nodes would run, skip, or block without writing a run."""

    body = body or ManagedPipelineRunPreviewRequest()
    with get_session() as session:
        project, definition = _load_definition_project(session, definition_id, user)
        try:
            preview = preview_pipeline_run(
                session,
                project=project,
                definition=definition,
                trigger_key=body.trigger_key,
            )
        except (ManagedPipelineValidationError, ManagedPipelineNotFoundError) as exc:
            raise _to_http_error(exc) from exc
        return _preview_read(preview)
