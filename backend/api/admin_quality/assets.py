"""Admin quality rule asset picker route."""

from __future__ import annotations

import uuid
from typing import Optional

import sqlalchemy as sa
from fastapi import APIRouter, Depends, Query
from sqlmodel import col

from backend.api.admin_quality.schemas import (
    QualityRuleAssetOption,
    QualityRuleAssetOptionsResponse,
)
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import assert_project_tenant_visible, get_session
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.assets.workspace_query import _kind_select_all, _resolve_kinds

router = APIRouter()


@router.get("/asset-options", response_model=QualityRuleAssetOptionsResponse)
def list_quality_rule_asset_options(
    q: str = "",
    kind: Optional[list[AssetKind]] = Query(default=None),
    project_id: Optional[list[uuid.UUID]] = Query(default=None),
    size: int = 25,
    _admin: AuthUser = Depends(
        require_tenant_capability("tenant.ontology.manage", read_tenant_records=True)
    ),
) -> QualityRuleAssetOptionsResponse:
    """DB-backed asset picker for quality rule configuration."""
    limit = max(1, min(size, 100))
    kinds = _resolve_kinds(kind)
    if not kinds:
        return QualityRuleAssetOptionsResponse(total=0, hits=[])
    selects = [_kind_select_all(info) for info in kinds if info.is_project_scoped]
    if not selects:
        return QualityRuleAssetOptionsResponse(total=0, hits=[])

    unioned = sa.union_all(*selects).subquery("quality_rule_asset_options")
    stmt = sa.select(
        unioned.c.id,
        unioned.c.kind,
        unioned.c.name,
        unioned.c.project_id,
        unioned.c.updated_at,
    ).where(unioned.c.archived_at.is_(None))
    count_stmt = (
        sa.select(sa.func.count()).select_from(unioned).where(unioned.c.archived_at.is_(None))
    )

    caller_tenant = get_tenant_id()
    if caller_tenant is not None:
        # A tenant-scoped caller picks only from its own tenant's projects; a
        # supplied project_id outside the tenant is rejected below.
        tenant_projects = sa.select(col(Project.id)).where(col(Project.tenant_id) == caller_tenant)
        stmt = stmt.where(unioned.c.project_id.in_(tenant_projects))
        count_stmt = count_stmt.where(unioned.c.project_id.in_(tenant_projects))
        if project_id:
            with get_session() as session:
                for supplied in project_id:
                    assert_project_tenant_visible(session, supplied)

    if project_id:
        stmt = stmt.where(unioned.c.project_id.in_(project_id))
        count_stmt = count_stmt.where(unioned.c.project_id.in_(project_id))

    needle = q.strip()
    if needle:
        pattern = f"%{needle.replace('%', r'\\%').replace('_', r'\\_')}%"
        search_clause = sa.or_(
            unioned.c.name.ilike(pattern, escape="\\"),
            sa.cast(unioned.c.id, sa.Text).ilike(pattern, escape="\\"),
        )
        stmt = stmt.where(search_clause)
        count_stmt = count_stmt.where(search_clause)

    stmt = stmt.order_by(sa.desc(unioned.c.updated_at), sa.asc(unioned.c.name)).limit(limit)

    with get_session() as session:
        rows = session.execute(stmt).mappings().all()
        total = int(session.execute(count_stmt).scalar_one())
        project_ids = {row["project_id"] for row in rows if row["project_id"] is not None}
        project_names: dict[uuid.UUID, str] = {}
        if project_ids:
            from sqlmodel import select

            project_names = {
                pid: name
                for pid, name in session.execute(
                    select(Project.id, Project.name).where(col(Project.id).in_(list(project_ids)))
                ).all()
            }

    return QualityRuleAssetOptionsResponse(
        total=total,
        hits=[
            QualityRuleAssetOption(
                id=str(row["id"]),
                kind=str(row["kind"]),
                name=str(row["name"]),
                description=project_names.get(row["project_id"], ""),
                project_id=str(row["project_id"]) if row["project_id"] is not None else None,
                project_name=project_names.get(row["project_id"]),
            )
            for row in rows
        ],
    )
