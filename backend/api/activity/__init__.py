"""Activity feed endpoints.

Two routers live here — per-project and per-asset — because they have
different URL shapes but share the same underlying reader
(:func:`backend.modules.activity.list_activity`). The reader owns
pagination, ordering, and cursor shape; these endpoints just map
HTTP → reader args + apply the auth gate.

Access on both: ``verify_project_capability("project.read")`` on the project
that owns the surface. Viewer is the weakest role and enough to
observe; callers without any effective role get 404 (same
anti-enumeration contract as the rest of the permission surface).
The per-asset endpoint looks up the asset row first to resolve its
project_id — the asset itself isn't the permission boundary, the
owning project is.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from backend.api.activity.run_health import router as run_health_router
from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_or_404,
    get_session,
    verify_asset_capability,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.models.projects.projects import Project
from backend.modules.activity import ActivityPage, list_active_work, list_activity
from backend.modules.activity.service import visible_asset_reference
from backend.modules.app_workspaces.compiler import JOB_TYPE as APP_BUILD_JOB_TYPE
from backend.modules.assets import AssetKind, model_for

router = APIRouter(prefix="/projects/{project_id}/activity", tags=["activity"])
asset_router = APIRouter(prefix="/assets/{kind}/{asset_id}/activity", tags=["activity"])
router.include_router(run_health_router)


@router.get("", response_model=ActivityPage)
def project_activity(
    project_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=200),
    cursor: Optional[str] = Query(default=None),
    user: AuthUser = Depends(get_current_user),
) -> ActivityPage:
    with get_session() as session:
        verify_project_capability(session, project_id, user, "project.read")
        verify_project_export_controls(
            session,
            project_id,
            user=user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        return list_activity(session, project_id=project_id, limit=limit, cursor=cursor)


@asset_router.get("", response_model=ActivityPage)
def asset_activity(
    kind: AssetKind,
    asset_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=200),
    cursor: Optional[str] = Query(default=None),
    user: AuthUser = Depends(get_current_user),
) -> ActivityPage:
    with get_session() as session:
        # Resolve the asset first so we can gate on its owning project.
        # 404 if the asset doesn't exist; 404 from verify_project_capability
        # if the caller has no effective role (anti-enumeration — the
        # two failure modes look identical to the client).
        asset = get_or_404(session, model_for(kind), asset_id, "Asset not found")
        verify_asset_capability(
            session,
            project_id=asset.project_id,
            asset_kind=kind,
            asset_id=asset_id,
            user=user,
            required_capability="project.read",
        )
        verify_project_export_controls(
            session,
            asset.project_id,
            user=user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        # Also scope by project_id as defense-in-depth. (asset_kind,
        # asset_id) is already unique within a kind's table, but a
        # UUID4 collision across projects would otherwise leak the
        # sibling project's events into this asset's feed. Passing the
        # asset's own project_id closes that window unconditionally.
        return list_activity(
            session,
            project_id=asset.project_id,
            asset_kind=kind.value,
            asset_id=asset_id,
            limit=limit,
            cursor=cursor,
        )


class HomeActivityEntry(BaseModel):
    """One line of the project home's merged feed."""

    id: str
    at: datetime
    actor: Optional[str]
    text: str
    kind: str
    #: Present for ``kind == "event"`` rows so the client can reuse its
    #: existing verb humanizer instead of this API growing a second one.
    verb: Optional[str] = None
    payload: Optional[dict] = None


class HomeActivityPage(BaseModel):
    entries: list[HomeActivityEntry]


class ActiveWorkEntry(BaseModel):
    """One unfinished project operation visible to project members."""

    id: str
    kind: str
    label: str
    status: str
    at: datetime
    workspace_kind: Optional[str] = None
    workspace_id: Optional[uuid.UUID] = None
    resource_id: Optional[uuid.UUID] = None


class ActiveWorkPage(BaseModel):
    items: list[ActiveWorkEntry]


@router.get("/active-work", response_model=ActiveWorkPage)
def project_active_work(
    project_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> ActiveWorkPage:
    """Return unfinished project work for Home and open workspace tabs."""

    with get_session() as session:
        verify_project_capability(session, project_id, user, "project.read")
        verify_project_export_controls(
            session,
            project_id,
            user=user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        return ActiveWorkPage(
            items=[
                ActiveWorkEntry.model_validate(item, from_attributes=True)
                for item in list_active_work(session, project_id)
            ]
        )


@router.get("/home", response_model=HomeActivityPage)
def project_home_activity(
    project_id: uuid.UUID,
    limit: int = Query(default=20, ge=1, le=50),
    user: AuthUser = Depends(get_current_user),
) -> HomeActivityPage:
    """The home page's "what happened" feed, merged from what the
    platform actually records.

    The DomainEvent stream alone is honest but sparse — most product
    writes never publish one — so this merges it with three ledgers
    that every project fills as a side effect of being used: workspace
    edits (their ``updated_at``), ingestion jobs, and asset
    materializations. Each source is one bounded indexed query; the
    merge is in memory over at most ``4 * limit`` rows.
    """

    import sqlalchemy as sa
    from sqlmodel import col, select

    from backend.models.access.users import User
    from backend.models.assets.materializations import AssetMaterialization
    from backend.models.connectors.ingestion_jobs import IngestionJob
    from backend.models.tables.spreadsheets import SpreadsheetWorkspace
    from backend.models.workspaces.app import AppWorkspace
    from backend.models.workspaces.network import NetworkWorkspace
    from backend.models.workspaces.ontology import OntologyWorkspace

    entries: list[HomeActivityEntry] = []
    with get_session() as session:
        verify_project_capability(session, project_id, user, "project.read")
        if session.get(Project, project_id) is None:
            return HomeActivityPage(entries=[])
        verify_project_export_controls(
            session,
            project_id,
            user=user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )

        # Presence chatter (realtime session/connection lifecycles) is
        # emitted on every page open — the snapshot service alone produces
        # dozens a night — and states nothing about the project's work.
        page = list_activity(
            session,
            project_id=project_id,
            limit=limit,
            exclude_verb_prefixes=("realtime.",),
        )
        for event in page.entries:
            entries.append(
                HomeActivityEntry(
                    id=f"event:{event.id}",
                    at=event.emitted_at,
                    actor=event.actor_display_name,
                    text=event.verb,
                    kind="event",
                    verb=event.verb,
                    payload=event.payload,
                )
            )

        workspace_models = (
            (AppWorkspace, "app"),
            (NetworkWorkspace, "network workspace"),
            (OntologyWorkspace, "ontology"),
            (SpreadsheetWorkspace, "spreadsheet"),
        )
        for model, label in workspace_models:
            rows = session.execute(
                select(col(model.id), col(model.name), col(model.updated_at))
                .where(col(model.project_id) == project_id)
                .where(col(model.archived_at).is_(None))
                .order_by(col(model.updated_at).desc())
                .limit(limit)
            ).all()
            for row in rows:
                entries.append(
                    HomeActivityEntry(
                        id=f"ws:{row[0]}",
                        at=row[2],
                        actor=None,
                        text=f"{row[1]} edited",
                        kind=label,
                    )
                )

        jobs = session.execute(
            sa.select(
                col(IngestionJob.id),
                col(IngestionJob.job_type),
                col(IngestionJob.status),
                col(IngestionJob.updated_at),
                col(User.display_name),
            )
            .join(User, col(User.id) == col(IngestionJob.started_by), isouter=True)
            .where(col(IngestionJob.project_id) == project_id)
            .where(col(IngestionJob.job_type) != APP_BUILD_JOB_TYPE)
            .order_by(col(IngestionJob.updated_at).desc())
            .limit(limit)
        ).all()
        for row in jobs:
            entries.append(
                HomeActivityEntry(
                    id=f"job:{row[0]}",
                    at=row[3],
                    actor=row[4],
                    text=f"ingest {row[1]} {row[2]}",
                    kind="ingest",
                )
            )

        materializations = session.execute(
            select(
                col(AssetMaterialization.id),
                col(AssetMaterialization.asset_kind),
                col(AssetMaterialization.emitted_at),
            )
            .where(col(AssetMaterialization.project_id) == project_id)
            .where(
                visible_asset_reference(
                    col(AssetMaterialization.asset_kind), col(AssetMaterialization.asset_id)
                )
            )
            .order_by(col(AssetMaterialization.emitted_at).desc())
            .limit(limit)
        ).all()
        for row in materializations:
            entries.append(
                HomeActivityEntry(
                    id=f"mat:{row[0]}",
                    at=row[2],
                    actor=None,
                    text=f"{row[1].replace('_', ' ')} materialized",
                    kind="materialization",
                )
            )

    entries.sort(key=lambda entry: entry.at, reverse=True)
    return HomeActivityPage(entries=entries[:limit])
