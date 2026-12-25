"""Endpoint orchestration for admin connector previews."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from backend.api.admin_connector_preview.contracts import PreviewRequest, PreviewResponse
from backend.api.admin_connector_preview.freshness import _freshness_projection
from backend.api.admin_connector_preview.pipelines import (
    _triggered_mappings,
    _triggered_pipelines,
)
from backend.api.admin_connector_preview.quota import _quota_projection
from backend.api.admin_connector_preview.shadow import _shadow_warning
from backend.api.admin_connector_preview.tables import _predict_tables
from backend.api.admin_connector_preview.validation import _run_validation
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session, verify_project_access
from backend.core.auth.base import AuthUser
from backend.core.connectors.sources.registry import SourceRegistry, SourceRegistryError

router = APIRouter()


@router.post("/preview", response_model=PreviewResponse)
def preview_connector(
    body: PreviewRequest,
    user: AuthUser = Depends(require_tenant_capability("tenant.integration.manage")),
) -> PreviewResponse:
    with get_session() as session:
        project = verify_project_access(session, body.project_id, user, capability="connector.read")

        try:
            source_cls = SourceRegistry.get(body.connector_type)
        except SourceRegistryError as exc:
            raise HTTPException(
                status_code=400,
                detail=f"Unknown connector type {body.connector_type!r}",
            ) from exc

        validation = _run_validation(source_cls, session, body, actor_id=user.user_id)
        output_kinds = list(source_cls.preview_output_kinds(body.config_json))
        predicted = (
            _predict_tables(source_cls, session, body, project_id=project.id)
            if "tables" in output_kinds
            else []
        )
        triggered_pipelines = _triggered_pipelines(session, body, project_id=project.id)
        triggered_mappings = _triggered_mappings(
            session, predicted=predicted, project_id=project.id
        )
        freshness = _freshness_projection(
            sync_interval_minutes=body.sync_interval_minutes,
            triggered_pipelines=triggered_pipelines,
        )
        shadow = _shadow_warning(source_cls, session, body, project_id=project.id)
        quota = _quota_projection(sync_interval_minutes=body.sync_interval_minutes)

        return PreviewResponse(
            validation=validation,
            output_kinds=output_kinds,
            predicted_tables=predicted,
            triggered_pipelines=triggered_pipelines,
            triggered_mappings=triggered_mappings,
            freshness_projection=freshness,
            shadow_warning=shadow,
            quota_projection=quota,
            sync_projection=quota,
        )
