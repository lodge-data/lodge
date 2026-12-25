"""Admin routes for discovering archived assets that can be restored.

This lives beside the disaster-recovery routes for URL history only. It is not
a deployment-wide surface: restoring an archived asset is a project action
(``asset.write.content``), so the list is a tenant asset-administration surface.
A system admin with no ambient tenant sees every tenant; anyone else sees their
ambient tenant, and every caller sees only rows the restore route would accept.
"""

from __future__ import annotations

import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlmodel import Session, or_, select

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.auth.system_admin import is_system_admin_request
from backend.core.middleware.tenant_context import get_tenant_id

router = APIRouter(prefix="/asset-restore")


class ArchivedAssetRow(BaseModel):
    """One archived asset row for the cross-kind admin restore list."""

    kind: str
    asset_id: uuid.UUID
    name: str
    project_id: Optional[uuid.UUID]
    project_name: Optional[str] = None
    archived_at: str
    restore_url: str
    versions_url: Optional[str] = None


class ArchivedAssetsResponse(BaseModel):
    rows: list[ArchivedAssetRow]
    truncated: bool


_KINDS_WITH_VERSION_ROUTES = {
    "transform": "/api/transforms/{asset_id}/versions",
    "document": "/api/documents/{asset_id}/versions",
    "datatable": "/api/tables/{asset_id}/versions",
}

_ARCHIVED_PAGE_LIMIT = 200


def _tenant_scope_for(user: AuthUser) -> uuid.UUID | None:
    """The tenant to confine the list to, or ``None`` for every tenant.

    Only a system-admin request (no home tenant, no ambient tenant) is unconfined.
    A system operator acting through ``X-Tenant-Id`` is administering that tenant.
    """
    if is_system_admin_request(user):
        return None
    tenant_id = get_tenant_id() or user.tenant_id
    if tenant_id is None:
        # A non-operator with no tenant has no tenant to administer. Refusing is
        # the fail-closed answer; an unconfined walk would be the escalation.
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tenant scope for this request",
        )
    return tenant_id


def _tenant_confined(stmt: Any, model_cls: Any, tenant_id: uuid.UUID) -> Any | None:
    """Confine ``stmt`` to ``tenant_id``, or ``None`` when the kind cannot be confined.

    A row belongs to the tenant whose project holds it, whatever its own stamp:
    rows written without an ambient tenant (a system admin working in the
    tenant's project, a background job) carry a NULL ``tenant_id`` yet are that
    project's, exactly as the tenant RLS policy treats them.
    """
    from backend.models.projects.projects import Project

    has_tenant = hasattr(model_cls, "tenant_id")
    if hasattr(model_cls, "project_id"):
        project_owned = Project.tenant_id == tenant_id
        return stmt.join(Project, Project.id == model_cls.project_id, isouter=True).where(
            or_(project_owned, model_cls.tenant_id == tenant_id) if has_tenant else project_owned
        )
    if has_tenant:
        return stmt.where(model_cls.tenant_id == tenant_id)
    return None


def _write_refused(session: Session, candidates: list[tuple[Any, Any]]) -> set[tuple[str, Any]]:
    """Page rows whose asset refuses the ``write`` operation restore needs.

    The rows were read on the governed request session, so assets the caller
    cannot see are already absent. One statement per project and kind, in the
    project's tenant: a system administrator's list spans tenants.
    """
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.models.projects.projects import get_project_tenant_id
    from backend.modules.permissions.data_access.operation_requirements import (
        denied_operations,
    )

    groups: dict[tuple[uuid.UUID, Any], list[uuid.UUID]] = {}
    for module, asset in candidates:
        project_id = getattr(asset, "project_id", None)
        if project_id is not None:
            groups.setdefault((project_id, module.kind), []).append(asset.id)
    refused: set[tuple[str, Any]] = set()
    for (project_id, asset_kind), asset_ids in groups.items():
        with tenant_scope(get_project_tenant_id(session, project_id)):
            denied = denied_operations(session, project_id, asset_kind, asset_ids, "write")
        refused.update(
            (asset_kind.value, asset_id) for asset_id, names in denied.items() if "" in names
        )
    return refused


def _project_allows_restore(session: Session, project_id: uuid.UUID, user: AuthUser) -> bool:
    """The project-level half of :func:`authorize_asset_restore`, decided once per
    project so rows in projects the caller cannot restore in are never read."""
    from backend.api.deps import (
        ProjectPolicyOperation,
        verify_project_export_controls,
        verify_project_irb_active,
    )
    from backend.core.authz.resolver import resolve_project_authz

    authz = resolve_project_authz(session, project_id, user)
    if authz is None or not authz.can("asset.write.content"):
        return False
    try:
        verify_project_irb_active(
            session, project_id, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
        verify_project_export_controls(
            session, project_id, user=user, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
    except HTTPException as exc:
        if exc.status_code in (status.HTTP_403_FORBIDDEN, status.HTTP_404_NOT_FOUND):
            return False
        raise
    return True


def _restorable_archived(
    session: Session,
    *,
    module: Any,
    model_cls: Any,
    user: AuthUser,
    tenant_id: uuid.UUID | None,
    limit: int,
    project_allowed: dict[uuid.UUID, bool],
) -> tuple[list[Any], bool]:
    """Newest archived rows of one kind the caller may restore, and whether more exist."""
    stmt = select(model_cls).where(model_cls.archived_at.is_not(None))
    if tenant_id is not None:
        confined = _tenant_confined(stmt, model_cls, tenant_id)
        if confined is None:
            return [], False
        stmt = confined
    if hasattr(model_cls, "project_id"):
        candidate_projects = session.scalars(
            stmt.with_only_columns(model_cls.project_id).distinct()
        ).all()
        for project_id in candidate_projects:
            if project_id is not None and project_id not in project_allowed:
                project_allowed[project_id] = _project_allows_restore(session, project_id, user)
        allowed = [pid for pid in candidate_projects if pid and project_allowed.get(pid)]
        if not allowed:
            return [], False
        stmt = stmt.where(model_cls.project_id.in_(allowed))
    stmt = stmt.order_by(model_cls.archived_at.desc(), model_cls.id)
    rows = list(session.scalars(stmt.limit(limit + 1)).all())
    return rows[:limit], len(rows) > limit


@router.get(
    "/archived",
    response_model=ArchivedAssetsResponse,
)
def list_archived_assets(
    user: AuthUser = Depends(require_tenant_capability("tenant.asset.manage")),
    kind: Optional[str] = None,
    limit: int = _ARCHIVED_PAGE_LIMIT,
) -> ArchivedAssetsResponse:
    """Return the newest archived assets the caller may restore, across kinds."""
    if limit < 1 or limit > _ARCHIVED_PAGE_LIMIT:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"limit must be 1..{_ARCHIVED_PAGE_LIMIT}",
        )

    from backend.models.projects.projects import Project
    from backend.modules.assets import gallery_visible_kinds, model_for

    tenant_id = _tenant_scope_for(user)
    rows: list[ArchivedAssetRow] = []
    truncated = False
    with get_session() as session:
        project_name_cache: dict[uuid.UUID, str | None] = {}
        project_allowed: dict[uuid.UUID, bool] = {}

        def project_name_for(project_id: uuid.UUID | None) -> str | None:
            if project_id is None:
                return None
            if project_id not in project_name_cache:
                project = session.get(Project, project_id)
                project_name_cache[project_id] = project.name if project else None
            return project_name_cache[project_id]

        kinds_to_walk = []
        for module in gallery_visible_kinds():
            if kind is not None and module.kind.value != kind:
                continue
            kinds_to_walk.append(module)
        if kind is not None and not kinds_to_walk:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"unknown asset kind: {kind!r}",
            )

        # Collect each kind's newest restorable-project rows in SQL, then keep
        # the newest ``limit`` across kinds and check the write operation on
        # those alone: the work is bounded by the page, never by how much a
        # tenant has archived.
        candidates: list[tuple[Any, Any]] = []
        for module in kinds_to_walk:
            model_cls = model_for(module.kind)
            if not hasattr(model_cls, "archived_at"):
                continue
            assets, kind_truncated = _restorable_archived(
                session,
                module=module,
                model_cls=model_cls,
                user=user,
                tenant_id=tenant_id,
                limit=limit,
                project_allowed=project_allowed,
            )
            truncated = truncated or kind_truncated
            candidates.extend((module, asset) for asset in assets)

        candidates.sort(key=lambda pair: pair[1].archived_at, reverse=True)
        truncated = truncated or len(candidates) > limit
        page = candidates[:limit]
        refused = _write_refused(session, page)
        for module, asset in page:
            if (module.kind.value, asset.id) in refused:
                continue
            asset_id: uuid.UUID = asset.id
            project_id = getattr(asset, "project_id", None)
            name = getattr(asset, module.name_column, None) or "(unnamed)"
            versions_path = _KINDS_WITH_VERSION_ROUTES.get(module.kind.value)
            rows.append(
                ArchivedAssetRow(
                    kind=module.kind.value,
                    asset_id=asset_id,
                    name=str(name),
                    project_id=project_id,
                    project_name=project_name_for(project_id),
                    archived_at=asset.archived_at.isoformat(),
                    restore_url=f"/api/assets/{module.kind.value}/{asset_id}/restore",
                    versions_url=(
                        versions_path.format(asset_id=str(asset_id)) if versions_path else None
                    ),
                )
            )

    return ArchivedAssetsResponse(rows=rows, truncated=truncated)


__all__ = ["ArchivedAssetRow", "ArchivedAssetsResponse", "router"]
