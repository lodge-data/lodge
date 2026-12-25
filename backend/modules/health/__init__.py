"""Asset health metrics module.

The :class:`AssetHealth` table stores the latest reading per
``(asset_kind, asset_id, metric_name)``. The worker
recomputes metrics on a schedule; the admin dashboard
reads them. This module exposes the write/read helpers both
consumers share.
"""

from backend.modules.health.compute import compute_asset_health
from backend.modules.health.service import (
    get_asset_health,
    health_by_metric,
    record_health,
)
from backend.modules.health.summary import (
    list_health_exception_assets,
    summarize_health_by_project_kind,
)

__all__ = [
    "compute_asset_health",
    "get_asset_health",
    "health_by_metric",
    "list_health_exception_assets",
    "record_health",
    "summarize_health_by_project_kind",
]
