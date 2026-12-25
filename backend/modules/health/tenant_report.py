"""The tenant asset-health report, read through database functions.

The report counts and lists every asset of the caller's tenant, so it must not
depend on the caller reading each project. The functions check
``tenant.asset.manage`` in SQL and return only counts, names and statuses
(see ``backend/migrations/tenant_asset_inventory.py``).
"""

from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from sqlmodel import Session

from backend.modules.assets.registry import get_kind


def summarize_tenant_health(session: Session) -> list[dict[str, Any]]:
    """Per-(project, kind) counts of the stamped tenant's assets by lineage status."""
    rows = session.execute(sa.text("SELECT * FROM public.lodge_admin_asset_health_summary()")).all()
    return [
        {
            "project_id": row.project_id,
            "project_name": row.project_name,
            "kind": row.kind,
            "total": int(row.total),
            "empty": int(row.empty),
            "isolated": int(row.isolated),
            "source": int(row.source),
            "terminal": int(row.terminal),
            "intermediate": int(row.intermediate),
            "unknown": int(row.unknown),
        }
        for row in rows
    ]


def list_tenant_health_exceptions(session: Session, *, limit: int = 500) -> list[dict[str, Any]]:
    """The assets behind the summary's exception counts, worst first."""
    rows = session.execute(
        sa.text("SELECT * FROM public.lodge_admin_asset_health_exceptions(:limit)"),
        {"limit": limit},
    ).all()
    result: list[dict[str, Any]] = []
    for row in rows:
        try:
            info = get_kind(row.kind)
        except ValueError:
            continue
        result.append(
            {
                "project_id": row.project_id,
                "project_name": row.project_name,
                "kind": info.kind.value,
                "asset_id": row.asset_id,
                "asset_name": row.asset_name,
                "status": row.status,
                "computed_at": row.computed_at,
                "updated_at": row.updated_at,
                "detail_url": info.route_template.format(
                    project_id=row.project_id, asset_id=row.asset_id
                ),
            }
        )
    return result
