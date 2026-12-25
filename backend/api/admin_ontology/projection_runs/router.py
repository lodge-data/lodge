"""Admin API for ontology projection run observability."""

from __future__ import annotations

from backend.api.admin_ontology.projection_runs.base import router
from backend.api.admin_ontology.projection_runs.contracts import (
    ProjectionRunCountsRead,
    ProjectionRunFunnelRead,
    ProjectionRunGroupAssetRead,
    ProjectionRunGroupCountsRead,
    ProjectionRunGroupRead,
    ProjectionRunListItemRead,
    ProjectionRunListRead,
    ProjectionRunObservabilityRead,
    ProjectionRunProjectorRead,
    ProjectionRunProofCheckRead,
    ProjectionRunProofRead,
    ProjectionRunPurgeCountsRead,
    ProjectionRunPurgePreviewRead,
    ProjectionRunPurgeRequest,
    ProjectionRunPurgeResultRead,
    ProjectionRunPurgeScopeRequest,
    ProjectionRunSourceRead,
    ProjectionRunStageRead,
    ProjectionRunSummaryRead,
)
from backend.api.admin_ontology.projection_runs.purge import (
    preview_projection_run_purge,
    purge_projection_run_outputs,
    register_projection_run_purge_routes,
)
from backend.api.admin_ontology.projection_runs.read import (
    get_projection_run,
    list_projection_runs,
)

# Read routes attach to the shared router via decorators at import time.
register_projection_run_purge_routes(router)

__all__ = [
    "ProjectionRunCountsRead",
    "ProjectionRunFunnelRead",
    "ProjectionRunGroupAssetRead",
    "ProjectionRunGroupCountsRead",
    "ProjectionRunGroupRead",
    "ProjectionRunListItemRead",
    "ProjectionRunListRead",
    "ProjectionRunObservabilityRead",
    "ProjectionRunProjectorRead",
    "ProjectionRunProofCheckRead",
    "ProjectionRunProofRead",
    "ProjectionRunPurgeCountsRead",
    "ProjectionRunPurgePreviewRead",
    "ProjectionRunPurgeRequest",
    "ProjectionRunPurgeResultRead",
    "ProjectionRunPurgeScopeRequest",
    "ProjectionRunSourceRead",
    "ProjectionRunStageRead",
    "ProjectionRunSummaryRead",
    "get_projection_run",
    "list_projection_runs",
    "preview_projection_run_purge",
    "purge_projection_run_outputs",
    "router",
]
