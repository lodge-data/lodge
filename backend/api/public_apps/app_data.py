"""The app data page: everything from the ontology an app reads, and where it comes from.

``GET /app-workspaces/{workspace_id}/data`` answers it for project admins: the
types and properties the app's code names and its visitors read, in its own
project and the source projects their owners approved, each with the mappings,
tables and upstream connectors, sheets and transforms that fill it, the last
refresh and any open alert. Built in ``modules.public_apps.app_data``.

Public apps serve Main, so the page reads Main. A source project the admin may
not open is listed without its name or contents.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict
from sqlmodel import Session

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_asset_capability,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.core.authz.resolver import has_capability
from backend.core.ontology.branch_scope import (
    current_project_branch_id,
    selected_branch_scope,
    visible_scoped_row_or_none,
)
from backend.models.projects.projects import Project
from backend.models.workspaces.app import AppWorkspace
from backend.models.workspaces.app_publications import PublicAppPublication
from backend.modules.activity.viewer_attention import viewer_attention_items
from backend.modules.assets import AssetKind
from backend.modules.public_apps import live_publication, published_app_id
from backend.modules.public_apps.app_data import ProjectAccess, TypeKind, app_data_report
from backend.modules.public_apps.sources import live_source_projects

router = APIRouter(prefix="/app-workspaces", tags=["app-workspaces"])

_NOT_FOUND = "App workspace not found"


class _Read(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class AppDataAlertRead(_Read):
    kind: Literal["failure", "layout", "freshness"]
    label: str
    reason: Optional[str]
    occurred_at: Optional[datetime]


class AppDataOriginRead(_Read):
    kind: str
    id: uuid.UUID
    name: str
    detail: Optional[str]
    refreshed_at: Optional[datetime]
    depth: int
    feeds: list[uuid.UUID]
    connector_type: Optional[str]


class AppDataTableRead(_Read):
    id: uuid.UUID
    name: str
    row_count: int
    refreshed_at: Optional[datetime]
    source_path: Optional[str]


class AppDataSourceRead(_Read):
    mapping_id: uuid.UUID
    mapping_name: str
    refreshed_at: Optional[datetime]
    refresh_paused: bool
    table: Optional[AppDataTableRead]
    origins: list[AppDataOriginRead]
    withheld_origins: int
    #: Upstream assets hidden only while their access is re-checked; counted, never named.
    updating_origins: int
    layout_problem: Optional[str]
    #: True when the table is hidden only while its access is re-checked after
    #: its data changed; it shows again once that finishes.
    table_access_updating: bool


class AppDataPropertyRead(_Read):
    name: str
    display_name: str
    in_code: bool
    last_read_at: Optional[datetime]


class AppDataLinkEndRead(_Read):
    name: str
    display_name: str
    icon: Optional[str]
    color: Optional[str]


class AppDataTypeRead(_Read):
    kind: TypeKind
    name: str
    display_name: str
    description: Optional[str]
    icon: Optional[str]
    color: Optional[str]
    record_count: Optional[int]
    link_from: Optional[AppDataLinkEndRead]
    link_to: Optional[AppDataLinkEndRead]
    in_code: bool
    last_read_at: Optional[datetime]
    properties: list[AppDataPropertyRead]
    sources: list[AppDataSourceRead]
    withheld_sources: int
    alerts: list[AppDataAlertRead]


class AppDataProjectRead(_Read):
    project_id: uuid.UUID
    name: Optional[str]
    role: Literal["app", "source"]
    readable: bool
    types: list[AppDataTypeRead]


class AppDataUnmatchedRead(_Read):
    kind: TypeKind
    name: str


class AppDataRead(_Read):
    app_name: str
    revision: Optional[int]
    published_at: Optional[datetime]
    bundle_scanned: bool
    first_recorded_at: Optional[datetime]
    projects: list[AppDataProjectRead]
    unmatched: list[AppDataUnmatchedRead]
    lineage_included: bool


def _workspace_or_404(session: Session, workspace_id: uuid.UUID) -> AppWorkspace:
    row = visible_scoped_row_or_none(session, AppWorkspace, workspace_id)
    if row is None or row.archived_at is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND)
    return row


def _source_access(
    session: Session,
    user: AuthUser,
    workspace: AppWorkspace,
    project_id: uuid.UUID,
    *,
    include_attention: bool = True,
) -> ProjectAccess | None:
    """An approved source project as this admin may see it, or ``None`` if it is gone."""
    project = session.get(Project, project_id)
    if project is None:
        return None
    readable = (
        project.tenant_id == workspace.tenant_id
        and has_capability(session, project_id, user, "project.read")
        and has_capability(session, project_id, user, "ontology.schema.read")
    )
    if readable:
        try:
            verify_project_export_controls(
                session, project_id, user, operation=ProjectPolicyOperation.ASSET_READ_METADATA
            )
        except HTTPException:
            readable = False
    if not readable:
        return ProjectAccess(project=project, role="source", readable=False)
    authz = verify_project_capability(session, project_id, user, "project.read")
    return ProjectAccess(
        project=project,
        role="source",
        readable=True,
        attention=tuple(viewer_attention_items(session, project, user, authz))
        if include_attention
        else (),
    )


def _projects(
    session: Session,
    user: AuthUser,
    workspace: AppWorkspace,
    project: Project,
    publication: PublicAppPublication | None,
    *,
    include_attention: bool = True,
) -> list[ProjectAccess]:
    authz = verify_project_capability(session, project.id, user, "project.read")
    projects = [
        ProjectAccess(
            project=project,
            role="app",
            readable=True,
            attention=tuple(viewer_attention_items(session, project, user, authz))
            if include_attention
            else (),
        )
    ]
    if publication is None:
        return projects
    for source_id in live_source_projects(
        session, app_id=publication.id, project_id=project.id, tenant_id=workspace.tenant_id
    ):
        with selected_branch_scope(None):
            access = _source_access(
                session, user, workspace, source_id, include_attention=include_attention
            )
        if access is not None:
            projects.append(access)
    return projects


@router.get("/{workspace_id}/data", response_model=AppDataRead)
def get_app_data(
    workspace_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
    include_sources: bool = Query(
        True, description="Include source chains and alerts; false returns usage only."
    ),
    include_lineage: bool = Query(
        True, description="Include upstream history, freshness and project alerts."
    ),
    source_mapping_id: uuid.UUID | None = Query(
        None, description="Trace only this readable source mapping."
    ),
    source_type: str | None = Query(
        None,
        min_length=1,
        max_length=200,
        description="Load source chains only for this type name.",
    ),
) -> AppDataRead:
    """The ontology this app reads and where each type's records come from."""

    with get_session() as session:
        workspace = _workspace_or_404(session, workspace_id)
        verify_asset_capability(
            session,
            project_id=workspace.project_id,
            asset_kind=AssetKind.APP_WORKSPACE,
            asset_id=workspace.id,
            user=user,
            required_capability="app.read",
            detail=_NOT_FOUND,
        )
        verify_project_capability(
            session, workspace.project_id, user, "project.settings.write", detail=_NOT_FOUND
        )
        verify_project_capability(
            session, workspace.project_id, user, "ontology.schema.read", detail=_NOT_FOUND
        )
        verify_project_export_controls(
            session,
            workspace.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        project = session.get(Project, workspace.project_id)
        if project is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND)
        on_branch = current_project_branch_id() is not None
        source_publication = live_publication(session, published_app_id(session, workspace))
        # On a branch, inspect the branch's own workspace code and ontology rather
        # than Main's published bundle or live visitor reads, while still showing
        # approved cross-project sources from Main.
        publication = None if on_branch else source_publication
        report = app_data_report(
            session,
            workspace=workspace,
            publication=publication,
            projects=_projects(
                session,
                user,
                workspace,
                project,
                source_publication,
                include_attention=include_sources and include_lineage,
            ),
            include_sources=include_sources,
            source_type=source_type,
            include_lineage=include_lineage,
            source_mapping_id=source_mapping_id,
            # Counts serve the type list: the usage read and the full report.
            # Drilldowns and the direct-source read reuse the list's counts.
            include_counts=source_type is None and (include_lineage or not include_sources),
        )
        return AppDataRead.model_validate(report)


__all__ = ["router"]
