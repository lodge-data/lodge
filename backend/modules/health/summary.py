"""Health dashboard aggregation queries.

Turns raw ``asset_health`` rows into the per-(project, kind) shape the
admin dashboard renders. All reads stay in one place so the
dashboard endpoint is thin and the aggregation logic has a single
home if the dashboard's shape evolves (extra metric columns, drill
breakdowns, sparklines).
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import datetime
from typing import Iterable, Optional

import sqlalchemy as sa
from sqlmodel import Session, col, select

from backend.models.assets.health import AssetHealth
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.assets.registry import gallery_visible_kinds, get_kind
from backend.modules.assets.workspace_query import _kind_select_all

_KNOWN_STATUSES = {"isolated", "source", "terminal", "intermediate"}


def _project_map(session: Session, project_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, str]:
    ids = [pid for pid in project_ids if pid is not None]
    if not ids:
        return {}
    stmt = sa.select(Project.id, Project.name).where(col(Project.id).in_(ids))
    return {pid: name for pid, name in session.execute(stmt).all()}


def summarize_health_by_project_kind(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID] = None,
    include_all_tenants: bool = False,
    exact_tenant: bool = False,
) -> list[dict]:
    """Group health metrics by ``(project_id, kind)``.

    Each row in the return has:
      - ``project_id``, ``project_name``
      - ``kind`` — the AssetKind value
      - ``total`` — every non-archived asset of this kind in the project
      - ``empty`` — assets whose kind reports ``size_metric == 0``
      - ``status`` breakdown: ``isolated``, ``source``, ``terminal``,
        ``intermediate``, ``unknown`` (no health row yet)

    Built in two round-trips regardless of row count:
      1. Union over every asset kind's table → one row per asset with
         (project_id, kind, id) — no JOINs across kinds.
      2. Left-join against ``asset_health`` for the ``lineage_status``
         metric, resolved in Python for cleanness.

    Keeps aggregation in-Python rather than a group-by in SQL to
    avoid having to re-invent the union column shape inside the
    aggregation. The working set is bounded by the asset count; the
    dashboard today displays ~hundreds to a few thousand rows.
    """
    # Pull every (project, kind, asset_id, tenant_id) tuple once.
    info_list = tuple(info for info in gallery_visible_kinds() if info.is_project_scoped)
    selects = [_kind_select_all(info) for info in info_list]
    unioned = sa.union_all(*selects).subquery("project_assets")
    asset_stmt = sa.select(
        unioned.c.project_id,
        unioned.c.kind,
        unioned.c.id,
        unioned.c.size_metric,
        unioned.c.tenant_id,
    ).where(unioned.c.archived_at.is_(None))
    if not include_all_tenants:
        if tenant_id is None:
            asset_stmt = asset_stmt.where(unioned.c.tenant_id.is_(None))
        elif exact_tenant:
            asset_stmt = asset_stmt.where(unioned.c.tenant_id == tenant_id)
        else:
            asset_stmt = asset_stmt.where(
                sa.or_(
                    unioned.c.tenant_id.is_(None),
                    unioned.c.tenant_id == tenant_id,
                )
            )
    asset_rows = session.execute(asset_stmt).all()

    # Pull every lineage_status reading once, tenant-scoped.
    health_stmt = select(
        col(AssetHealth.tenant_id),
        col(AssetHealth.asset_kind),
        col(AssetHealth.asset_id),
        col(AssetHealth.value),
    ).where(col(AssetHealth.metric_name) == "lineage_status")
    if not include_all_tenants:
        if tenant_id is None:
            health_stmt = health_stmt.where(col(AssetHealth.tenant_id).is_(None))
        else:
            health_stmt = health_stmt.where(
                sa.or_(
                    col(AssetHealth.tenant_id).is_(None),
                    col(AssetHealth.tenant_id) == tenant_id,
                )
            )
    status_map: dict[tuple[Optional[uuid.UUID], str, uuid.UUID], str] = {}
    for health_tenant_id, kind_str, asset_id, value in session.execute(health_stmt).all():
        if isinstance(value, dict):
            status = value.get("status")
            if isinstance(status, str):
                status_map[(health_tenant_id, kind_str, asset_id)] = status

    # Aggregate in Python.
    buckets: dict[tuple[uuid.UUID, str], dict[str, int]] = defaultdict(
        lambda: {
            "total": 0,
            "empty": 0,
            "isolated": 0,
            "source": 0,
            "terminal": 0,
            "intermediate": 0,
            "unknown": 0,
        }
    )
    project_ids: set[uuid.UUID] = set()
    for project_id, kind_str, asset_id, size_metric, asset_tenant_id in asset_rows:
        if project_id is None:
            continue
        project_ids.add(project_id)
        bucket = buckets[(project_id, kind_str)]
        bucket["total"] += 1
        if size_metric is not None and size_metric == 0:
            bucket["empty"] += 1
        status = status_map.get(
            (asset_tenant_id, kind_str, asset_id),
            status_map.get((None, kind_str, asset_id), "unknown"),
        )
        if status in bucket:
            bucket[status] += 1
        else:
            # Unknown status label — count it under ``unknown`` rather
            # than silently dropping, so the dashboard's totals add up.
            bucket["unknown"] += 1

    name_map = _project_map(session, project_ids)

    rows: list[dict] = []
    for (project_id, kind_str), counts in buckets.items():
        try:
            kind = AssetKind(kind_str)
        except ValueError:
            continue
        rows.append(
            {
                "project_id": project_id,
                "project_name": name_map.get(project_id),
                "kind": kind.value,
                **counts,
            }
        )
    # Stable sort: project name, then kind, so the frontend doesn't
    # reshuffle between requests.
    rows.sort(
        key=lambda r: (
            (r["project_name"] or "").lower(),
            r["kind"],
        )
    )
    return rows


def list_health_exception_assets(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID] = None,
    include_all_tenants: bool = False,
    exact_tenant: bool = False,
    limit: int = 500,
) -> list[dict]:
    """Return individual assets that need health review.

    The summary endpoint tells admins where exceptions cluster. This
    companion query lists the concrete assets behind those counts so a
    reviewer can open the workspace, inspect lineage, or rerun health
    compute. ``unknown`` means no ``lineage_status`` metric exists for
    the asset yet; ``isolated`` means health compute ran and found no
    upstream or downstream lineage edges.

    ``exact_tenant`` (with ``tenant_id`` set) confines the assets to that
    tenant alone; by default legacy deployment-level (NULL-tenant) assets are
    also included.
    """
    info_list = tuple(info for info in gallery_visible_kinds() if info.is_project_scoped)
    selects = [_kind_select_all(info) for info in info_list]
    unioned = sa.union_all(*selects).subquery("project_assets")
    asset_stmt = sa.select(
        unioned.c.project_id,
        unioned.c.kind,
        unioned.c.id,
        unioned.c.name,
        unioned.c.size_metric,
        unioned.c.tenant_id,
        unioned.c.updated_at,
    ).where(unioned.c.archived_at.is_(None))
    if not include_all_tenants:
        if tenant_id is None:
            asset_stmt = asset_stmt.where(unioned.c.tenant_id.is_(None))
        elif exact_tenant:
            asset_stmt = asset_stmt.where(unioned.c.tenant_id == tenant_id)
        else:
            asset_stmt = asset_stmt.where(
                sa.or_(
                    unioned.c.tenant_id.is_(None),
                    unioned.c.tenant_id == tenant_id,
                )
            )
    asset_rows = session.execute(asset_stmt).all()

    health_stmt = select(
        col(AssetHealth.tenant_id),
        col(AssetHealth.asset_kind),
        col(AssetHealth.asset_id),
        col(AssetHealth.value),
        col(AssetHealth.computed_at),
    ).where(col(AssetHealth.metric_name) == "lineage_status")
    if not include_all_tenants:
        if tenant_id is None:
            health_stmt = health_stmt.where(col(AssetHealth.tenant_id).is_(None))
        else:
            health_stmt = health_stmt.where(
                sa.or_(
                    col(AssetHealth.tenant_id).is_(None),
                    col(AssetHealth.tenant_id) == tenant_id,
                )
            )

    status_map: dict[tuple[Optional[uuid.UUID], str, uuid.UUID], tuple[str, datetime]] = {}
    for health_tenant_id, kind_str, asset_id, value, computed_at in session.execute(
        health_stmt
    ).all():
        if isinstance(value, dict):
            status = value.get("status")
            if isinstance(status, str):
                status_map[(health_tenant_id, kind_str, asset_id)] = (
                    status,
                    computed_at,
                )

    project_ids = {project_id for project_id, *_ in asset_rows if project_id is not None}
    name_map = _project_map(session, project_ids)

    rows: list[dict] = []
    for (
        project_id,
        kind_str,
        asset_id,
        name,
        size_metric,
        asset_tenant_id,
        updated_at,
    ) in asset_rows:
        if project_id is None:
            continue
        status, computed_at = status_map.get(
            (asset_tenant_id, kind_str, asset_id),
            status_map.get((None, kind_str, asset_id), ("unknown", None)),
        )
        if status not in _KNOWN_STATUSES:
            status = "unknown"
        is_empty = size_metric is not None and size_metric == 0
        if is_empty:
            exception_status = "empty"
        elif status in {"isolated", "unknown"}:
            exception_status = status
        else:
            continue
        try:
            info = get_kind(kind_str)
        except ValueError:
            continue
        rows.append(
            {
                "project_id": project_id,
                "project_name": name_map.get(project_id),
                "kind": info.kind.value,
                "asset_id": asset_id,
                "asset_name": name,
                "status": exception_status,
                "computed_at": computed_at,
                "updated_at": updated_at,
                "detail_url": info.route_template.format(
                    project_id=project_id,
                    asset_id=asset_id,
                ),
            }
        )

    rows.sort(
        key=lambda r: (
            {"unknown": 0, "empty": 1, "isolated": 2}.get(r["status"], 3),
            (r["project_name"] or "").lower(),
            r["kind"],
            (r["asset_name"] or "").lower(),
        )
    )
    return rows[:limit]
