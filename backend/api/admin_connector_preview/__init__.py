"""Admin connector preview route facade."""

from __future__ import annotations

from backend.api.admin_connector_preview.contracts import (
    FreshnessProjection,
    PredictedTable,
    PreviewRequest,
    PreviewResponse,
    QuotaProjection,
    ShadowWarning,
    TriggeredMapping,
    TriggeredPipeline,
    ValidationIssue,
    ValidationReport,
)
from backend.api.admin_connector_preview.endpoint import preview_connector
from backend.api.admin_connector_preview.freshness import _freshness_projection
from backend.api.admin_connector_preview.pipelines import (
    _triggered_mappings,
    _triggered_pipelines,
)
from backend.api.admin_connector_preview.quota import _quota_projection
from backend.api.admin_connector_preview.router import router
from backend.api.admin_connector_preview.shadow import (
    _has_overlap,
    _scope_signature,
    _shadow_warning,
)
from backend.api.admin_connector_preview.tables import _predict_tables
from backend.api.admin_connector_preview.validation import _run_validation

__all__ = [
    "FreshnessProjection",
    "PredictedTable",
    "PreviewRequest",
    "PreviewResponse",
    "QuotaProjection",
    "ShadowWarning",
    "TriggeredMapping",
    "TriggeredPipeline",
    "ValidationIssue",
    "ValidationReport",
    "_freshness_projection",
    "_has_overlap",
    "_predict_tables",
    "_quota_projection",
    "_run_validation",
    "_scope_signature",
    "_shadow_warning",
    "_triggered_mappings",
    "_triggered_pipelines",
    "preview_connector",
    "router",
]
