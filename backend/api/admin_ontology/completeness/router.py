"""Admin ontology completeness and freshness endpoint."""

from __future__ import annotations

from fastapi import APIRouter

from backend.api.admin_ontology.completeness.queries import (
    _latest_profiles,
    _latest_projection_runs,
    _latest_runs,
    _normalise,
    _project_tenant_filter,
)
from backend.api.admin_ontology.completeness.routes import router as routes_router
from backend.api.admin_ontology.completeness.schemas import (
    OntologyCompletenessAssetRow,
    OntologyCompletenessMappingRow,
    OntologyCompletenessPolicy,
    OntologyCompletenessResponse,
    OntologyCompletenessSummary,
    OntologyCoverageStatus,
    OntologyProfileStatus,
)
from backend.api.admin_ontology.completeness.status import (
    _contract_metadata,
    _contract_status,
    _freshness_reason,
    _mapping_status,
    _profile_status,
    _projection_metadata_int,
    _projection_needs_review,
    _projection_profile_completed,
    _projection_status,
    _rollup_status,
)

router = APIRouter(tags=["admin", "ontology"])
router.include_router(routes_router, prefix="/admin/ontology/completeness")

__all__ = [
    "OntologyCompletenessAssetRow",
    "OntologyCompletenessMappingRow",
    "OntologyCompletenessPolicy",
    "OntologyCompletenessResponse",
    "OntologyCompletenessSummary",
    "OntologyCoverageStatus",
    "OntologyProfileStatus",
    "_contract_metadata",
    "_contract_status",
    "_freshness_reason",
    "_latest_profiles",
    "_latest_projection_runs",
    "_latest_runs",
    "_mapping_status",
    "_normalise",
    "_profile_status",
    "_project_tenant_filter",
    "_projection_metadata_int",
    "_projection_needs_review",
    "_projection_profile_completed",
    "_projection_status",
    "_rollup_status",
    "router",
]
