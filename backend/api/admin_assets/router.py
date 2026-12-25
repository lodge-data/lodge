"""Admin asset registry endpoint facade."""

from __future__ import annotations

from fastapi import APIRouter

from backend.api.admin_assets.backfill import router as backfill_router
from backend.api.admin_assets.execution import router as execution_router
from backend.api.admin_assets.execution_helpers import (
    _cascade_targets,
    _execute_dynamic_backfill,
    _execution_dedupe_key,
    _planned_dynamic_backfill,
    _record_failed_execution,
    _record_run_failures,
    _scoped_dynamic_partition_keys,
    _validate_dynamic_partition_keys,
)
from backend.api.admin_assets.materialize import router as materialize_router
from backend.api.admin_assets.query_helpers import (
    _KEY_TO_LINEAGE_KIND,
    _LINEAGE_KIND_TO_REPAIR_ASSET_KEY,
    _describe_partitions,
    _execution_row,
    _hydrate_asset_labels,
    _partition_scope_model,
    _policy_read,
    _repair_asset_key,
    _row_tenant_id,
    _safe_asset_key_preview,
    _stale_downstream_count,
    _utc_dt,
    _verify_project_scope,
)
from backend.api.admin_assets.registry import router as registry_router
from backend.api.admin_assets.schemas import (
    AssetDetailResponse,
    AssetGraphExecutionRow,
    AssetGraphExecutionsResponse,
    AssetGraphOpsDashboardResponse,
    AssetListResponse,
    AssetRow,
    AssetRunResultResponse,
    BackfillPlannedPartition,
    BackfillRequest,
    BackfillResponse,
    MaterializationRow,
    MaterializationsResponse,
    MaterializeRequest,
    MaterializeResponse,
    PartitionKeysResponse,
    PartitionRunResultResponse,
    PartitionShape,
    StaleMaterializationRow,
    StaleMaterializationsResponse,
)
from backend.api.admin_assets.stale import router as stale_router
from backend.modules.asset_graph.dispatch import dispatch_single_asset

router = APIRouter(prefix="/admin", tags=["admin", "assets"])
for route in (
    registry_router,
    execution_router,
    stale_router,
    backfill_router,
    materialize_router,
):
    router.include_router(route)

__all__ = [
    "AssetDetailResponse",
    "AssetGraphExecutionRow",
    "AssetGraphExecutionsResponse",
    "AssetGraphOpsDashboardResponse",
    "AssetListResponse",
    "AssetRow",
    "AssetRunResultResponse",
    "BackfillPlannedPartition",
    "BackfillRequest",
    "BackfillResponse",
    "MaterializationRow",
    "MaterializationsResponse",
    "MaterializeRequest",
    "MaterializeResponse",
    "PartitionKeysResponse",
    "PartitionRunResultResponse",
    "PartitionShape",
    "StaleMaterializationRow",
    "StaleMaterializationsResponse",
    "_KEY_TO_LINEAGE_KIND",
    "_LINEAGE_KIND_TO_REPAIR_ASSET_KEY",
    "_cascade_targets",
    "_describe_partitions",
    "_execute_dynamic_backfill",
    "_execution_dedupe_key",
    "_execution_row",
    "_hydrate_asset_labels",
    "_partition_scope_model",
    "_planned_dynamic_backfill",
    "_policy_read",
    "_record_failed_execution",
    "_record_run_failures",
    "_repair_asset_key",
    "_row_tenant_id",
    "_safe_asset_key_preview",
    "_scoped_dynamic_partition_keys",
    "_stale_downstream_count",
    "_utc_dt",
    "_validate_dynamic_partition_keys",
    "_verify_project_scope",
    "dispatch_single_asset",
    "router",
]
