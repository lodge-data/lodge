"""Real workspace screenshots: pending feed, upload, and serving.

The snapshotter service (a headless browser worker) drives the first
two endpoints as a system admin: it asks which workspaces have been
edited since their last capture, screenshots each one's page (an app
alone on its run page, any other kind on its standalone page), and posts
the image back. The third endpoint serves the stored
image to any project member.

Branch note on serving: a member on one branch can fetch the capture
of another branch's copy. Branch membership is project-wide (there is
no per-branch ACL; any member may check out any branch), so the pixels
disclose nothing a branch switch would not.

Image requests cannot carry the product's branch header. Resolve the
capture across branches, then authorize its workspace inside the capture's
own branch. Project capabilities and the asset's narrowing audience still
apply; the request's ambient branch must not hide the workspace.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel
from sqlalchemy import or_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.auth.dependencies import require_system_admin
from backend.api.deps import get_session, verify_asset_capability
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import BranchScopeViolation, selected_branch_scope
from backend.core.ontology.branch_visibility import main_owned_clause
from backend.core.ontology.branch_write_fence import require_writable_branch
from backend.models.base import new_uuid
from backend.models.project_branches import ProjectBranch
from backend.models.tables.spreadsheets import SpreadsheetWorkspace
from backend.models.workspaces.app import AppWorkspace
from backend.models.workspaces.network import NetworkWorkspace
from backend.models.workspaces.ontology import OntologyWorkspace
from backend.models.workspaces.thumbnails import (
    CAPTURE_KIND_BY_RESOURCE_KIND,
    WorkspaceThumbnail,
)
from backend.modules.app_workspaces.run_path import app_run_path
from backend.modules.assets import AssetKind
from backend.modules.object_storage import project_storage_scope
from backend.modules.object_storage.factory import get_object_storage

router = APIRouter(prefix="/workspace-thumbnails", tags=["workspace-thumbnails"])


@dataclass(frozen=True)
class _CaptureKind:
    """How the snapshotter captures one kind.

    ``model`` carries the kind's freshness. ``path`` is the page photographed.
    ``region``: the page marks what to photograph (``data-snapshot-target``)
    and when it is ready (``data-snapshot-ready`` inside it), so the capture
    waits for it and is cropped to it.
    ``Any`` rather than ``type[SQLModel]``: the four models share the queried
    columns structurally, not through a common protocol, and this registry is
    the one place that knows which models qualify.
    """

    model: Any
    path: Callable[[uuid.UUID, uuid.UUID], str]
    region: bool = False


def _standalone(workspace_type: str) -> Callable[[uuid.UUID, uuid.UUID], str]:
    return lambda project, workspace: (
        f"/projects/{project}/workspaces/{workspace_type}/{workspace}/standalone"
    )


# The kinds the snapshotter captures. An app is photographed alone on its run
# page, as people open it, never inside the editor's Lodge chrome; the other
# kinds on their standalone workspace page.
# Extending capture to another kind is one entry here plus nothing else.
_CAPTURE_KINDS: dict[str, _CaptureKind] = {
    "app": _CaptureKind(AppWorkspace, app_run_path, region=True),
    "network": _CaptureKind(NetworkWorkspace, _standalone("network")),
    "ontology": _CaptureKind(OntologyWorkspace, _standalone("ontology")),
    "spreadsheet": _CaptureKind(SpreadsheetWorkspace, _standalone("spreadsheet")),
}

_THUMBNAIL_ASSET_KINDS = {
    kind: AssetKind(resource_kind) for resource_kind, kind in CAPTURE_KIND_BY_RESOURCE_KIND.items()
}

# A workspace edited seconds ago is probably still being edited; let it
# settle so one editing session costs one capture, not twenty.
_SETTLE = timedelta(minutes=5)

_MAX_IMAGE_BYTES = 4 * 1024 * 1024

_ALLOWED_IMAGE_TYPES = ("image/jpeg", "image/png", "image/webp")


class PendingCapture(BaseModel):
    workspace_kind: str
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    project_branch_id: Optional[uuid.UUID]
    source_updated_at: datetime
    capture_path: str
    region: bool


@router.get("/pending", response_model=list[PendingCapture])
def pending_captures(
    limit: int = Query(default=20, ge=1, le=100),
    _admin: AuthUser = Depends(require_system_admin),
) -> list[PendingCapture]:
    """Workspaces whose screenshot is missing or older than their edits.

    Runs unscoped by branch on purpose: branch copies are their own rows
    with their own ids, and each is captured under its own branch.
    Ordered stalest-first so a backlog drains oldest edits first.
    """

    out: list[PendingCapture] = []
    now = datetime.now(timezone.utc)
    with get_session() as session:
        for kind, capture in _CAPTURE_KINDS.items():
            model = capture.model
            thumb = (
                select(WorkspaceThumbnail)
                .where(col(WorkspaceThumbnail.workspace_kind) == kind)
                .subquery()
            )
            rows = session.execute(
                select(
                    col(model.id),
                    col(model.project_id),
                    col(model.project_branch_id),
                    col(model.updated_at),
                )
                .join_from(
                    model,
                    thumb,
                    thumb.c.workspace_id == col(model.id),
                    isouter=True,
                )
                .where(col(model.archived_at).is_(None))
                # Main or a writable branch (project_branch_is_active's rule):
                # any other upload is refused, and would be retried every cycle.
                .where(
                    or_(
                        main_owned_clause(model),
                        col(model.project_branch_id).in_(
                            select(col(ProjectBranch.id))
                            .where(col(ProjectBranch.status) == "active")
                            .where(col(ProjectBranch.archived_at).is_(None))
                        ),
                    )
                )
                .where(col(model.updated_at) <= now - _SETTLE)
                .where(
                    or_(
                        thumb.c.id.is_(None),
                        thumb.c.source_updated_at < col(model.updated_at),
                    )
                )
                .order_by(col(model.updated_at).asc())
                .limit(limit)
                # The ambient hook would otherwise pin this to main; the
                # whole point of the feed is every branch's own copy.
                .execution_options(include_all_project_branches=True)
            ).all()
            for row in rows:
                out.append(
                    PendingCapture(
                        workspace_kind=kind,
                        workspace_id=row[0],
                        project_id=row[1],
                        project_branch_id=row[2],
                        source_updated_at=row[3],
                        capture_path=capture.path(row[1], row[0]),
                        region=capture.region,
                    )
                )
    out.sort(key=lambda pending: pending.source_updated_at)
    return out[:limit]


@router.post("/{workspace_kind}/{workspace_id}", status_code=status.HTTP_204_NO_CONTENT)
async def upload_thumbnail(
    workspace_kind: str,
    workspace_id: uuid.UUID,
    request: Request,
    source_updated_at: datetime = Query(...),
    width: int = Query(default=0, ge=0),
    height: int = Query(default=0, ge=0),
    _admin: AuthUser = Depends(require_system_admin),
) -> Response:
    entry = _CAPTURE_KINDS.get(workspace_kind)
    if entry is None:
        raise HTTPException(status_code=422, detail=f"Unknown capture kind: {workspace_kind}")
    model = entry.model

    data = await request.body()
    if not data:
        raise HTTPException(status_code=422, detail="Empty image body")
    if len(data) > _MAX_IMAGE_BYTES:
        raise HTTPException(status_code=413, detail="Image exceeds the 4 MB capture limit")
    content_type = request.headers.get("content-type", "image/jpeg")
    if content_type not in _ALLOWED_IMAGE_TYPES:
        raise HTTPException(status_code=422, detail=f"Unsupported image type: {content_type}")

    with get_session() as session:
        workspace = session.execute(
            select(
                col(model.project_id),
                col(model.tenant_id),
                col(model.project_branch_id),
            )
            .where(col(model.id) == workspace_id)
            .execution_options(include_all_project_branches=True)
        ).first()
        if workspace is None:
            raise HTTPException(status_code=404, detail="Workspace not found")
        project_id, tenant_id, branch_id = workspace
        if branch_id is not None:
            # Before the put: a refusal at the row would already have replaced
            # the image. The fence holds until commit, through the upsert.
            try:
                require_writable_branch(session, branch_id, BranchScopeViolation)
            except BranchScopeViolation as exc:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

        object_key = f"workspace-thumbnails/{tenant_id}/{workspace_kind}/{workspace_id}"
        # A tenantless project has no tenant scope; project_storage_scope binds
        # its tenantless-projects/ prefix instead of raising UnscopedAccessError.
        with project_storage_scope(tenant_id, project_id):
            get_object_storage().put(object_key, data, content_type=content_type)

        captured_at = datetime.now(timezone.utc)
        capture = {
            "object_key": object_key,
            "content_type": content_type,
            "width": width,
            "height": height,
            "source_updated_at": source_updated_at,
            "captured_at": captured_at,
            "updated_at": captured_at,
        }
        insert = pg_insert(WorkspaceThumbnail).values(
            id=new_uuid(),
            created_at=captured_at,
            tenant_id=tenant_id,
            project_id=project_id,
            project_branch_id=branch_id,
            workspace_kind=workspace_kind,
            workspace_id=workspace_id,
            **capture,
        )
        # A concurrent upload for the same workspace may insert first; update
        # its row instead of violating the key. Only a row on the workspace's
        # own branch is updated: the merge moves a capture with its workspace.
        upsert = insert.on_conflict_do_update(
            constraint="uq_workspace_thumbnail_target",
            set_=capture,
            where=col(WorkspaceThumbnail.project_branch_id).is_not_distinct_from(branch_id),
        ).returning(col(WorkspaceThumbnail.id))
        with selected_branch_scope(branch_id):
            written = session.execute(upsert).first()
            if written is None:
                session.rollback()
                raise HTTPException(
                    status_code=409,
                    detail="This workspace's capture is held by another branch",
                )
            session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{workspace_kind}/{workspace_id}")
def serve_thumbnail(
    workspace_kind: str,
    workspace_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> Response:
    with get_session() as session:
        row = session.exec(
            select(WorkspaceThumbnail)
            .where(col(WorkspaceThumbnail.workspace_kind) == workspace_kind)
            .where(col(WorkspaceThumbnail.workspace_id) == workspace_id)
            .execution_options(include_all_project_branches=True)
        ).first()
        if row is None:
            raise HTTPException(status_code=404, detail="No screenshot captured yet")
        asset_kind = _THUMBNAIL_ASSET_KINDS.get(workspace_kind)
        if asset_kind is None:
            raise HTTPException(status_code=404, detail="No screenshot captured yet")
        with selected_branch_scope(row.project_branch_id):
            verify_asset_capability(
                session,
                project_id=row.project_id,
                asset_kind=asset_kind,
                asset_id=workspace_id,
                user=user,
                required_capability="asset.read.metadata",
                detail="No screenshot captured yet",
            )
        tenant_id = row.tenant_id
        project_id = row.project_id
        content_type = row.content_type
        object_key = row.object_key
    try:
        with project_storage_scope(tenant_id, project_id):
            data = get_object_storage().get(object_key)
    except Exception as exc:  # blob missing = honest 404, not a 500
        raise HTTPException(status_code=404, detail="Screenshot blob missing") from exc
    return Response(
        content=data,
        media_type=content_type,
        headers={
            # The serving URL carries the capture timestamp as ?v=, so the
            # bytes behind one URL never change and may cache hard.
            "Cache-Control": "private, max-age=86400, immutable",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": "inline",
        },
    )
