"""Data table version snapshot routes."""

from __future__ import annotations

import logging
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from backend.api.auth import get_current_user
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.core.tables.ingestion.branching import (
    branch_for_table_write,
    require_branch_owned_table,
    visible_table_or_none,
)
from backend.models.assets.versions import AssetVersionRead, AssetVersionSummary
from backend.models.tables.data_tables import DataTableRead
from backend.modules.assets import AssetKind
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.versions import (
    AssetVersionNotFoundError,
    DatatableSnapshotError,
    RestoreError,
    build_version_diff_response,
    count_versions,
    get_version,
    list_versions,
    restore_datatable_metadata,
    snapshot_datatable,
)

router = APIRouter()
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Version snapshots
# ---------------------------------------------------------------------------


class SnapshotRequest(BaseModel):
    """Optional body for manual snapshot. ``label`` is a free-form
    human tag ("pre-review", "2026-Q1") operators apply when they
    want a named checkpoint. Capped at 256 chars to match the
    storage column; without this cap, a 10 MB label would be
    fully parsed and allocated before the ORM truncation error
    rejected it at write time — 422 here is cheaper + clearer."""

    label: Optional[str] = Field(default=None, max_length=256)


@router.post(
    "/{table_id}/versions",
    response_model=AssetVersionSummary,
    status_code=status.HTTP_201_CREATED,
)
def create_table_version(
    table_id: uuid.UUID,
    body: SnapshotRequest | None = None,
    user: AuthUser = Depends(get_current_user),
) -> AssetVersionSummary:
    """Pin a manual snapshot of the datatable. Auto-snapshots also
    fire from the ingest path on upload/re-upload; this route
    lets operators label a specific state ("before schema merge")."""
    with get_session() as session:
        dt = visible_table_or_none(session, table_id)
        if dt is None:
            raise HTTPException(status_code=404, detail="Table not found")
        verify_project_access(session, dt.project_id, user, capability="asset.read.content")
        verify_project_capability(session, dt.project_id, user, "asset.write.content")
        verify_project_export_controls(
            session,
            dt.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        branch = branch_for_table_write(session, project_id=dt.project_id)
        try:
            dt = require_branch_owned_table(session, branch, dt, action="snapshot it")
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        label = body.label if body is not None else None
        try:
            version = snapshot_datatable(session, table_id, label=label, actor_id=parse_actor(user))
        except DatatableSnapshotError as e:
            raise HTTPException(status_code=500, detail=str(e)) from e
        session.commit()
        session.refresh(version)
        return AssetVersionSummary.model_validate(version)


@router.get("/{table_id}/versions", response_model=list[AssetVersionSummary])
def list_table_versions(
    table_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(get_current_user),
) -> list[AssetVersionSummary]:
    """List snapshots newest-first. Returns summaries without the
    snapshot blob so a long history doesn't blow the response
    size — clients fetch a specific version's full payload via
    the detail endpoint."""
    with get_session() as session:
        dt = visible_table_or_none(session, table_id)
        if dt is None:
            raise HTTPException(status_code=404, detail="Table not found")
        verify_project_access(session, dt.project_id, user, capability="asset.read.metadata")
        verify_project_export_controls(
            session,
            dt.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        rows = list_versions(session, AssetKind.DATATABLE, table_id, limit=limit, offset=offset)
        return [AssetVersionSummary.model_validate(r) for r in rows]


@router.get("/{table_id}/versions/count")
def count_table_versions(
    table_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Exact version count. Useful for paginating the history UI
    without a separate scroll-to-end probe."""
    with get_session() as session:
        dt = visible_table_or_none(session, table_id)
        if dt is None:
            raise HTTPException(status_code=404, detail="Table not found")
        verify_project_access(session, dt.project_id, user, capability="asset.read.metadata")
        verify_project_export_controls(
            session,
            dt.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        return {"count": count_versions(session, AssetKind.DATATABLE, table_id)}


@router.get(
    "/{table_id}/versions/{version_id}",
    response_model=AssetVersionRead,
)
def read_table_version(
    table_id: uuid.UUID,
    version_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> AssetVersionRead:
    """Fetch the full snapshot (columns + row_count + sample rows)."""
    with get_session() as session:
        dt = visible_table_or_none(session, table_id)
        if dt is None:
            raise HTTPException(status_code=404, detail="Table not found")
        verify_project_access(session, dt.project_id, user, capability="asset.read.content")
        verify_project_export_controls(
            session,
            dt.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        try:
            version = get_version(session, version_id)
        except AssetVersionNotFoundError as e:
            raise HTTPException(status_code=404, detail=str(e)) from e
        # Defense in depth: the version row carries its own
        # asset_id; reject any request that tries to read a
        # version of a different table through this route (would
        # otherwise leak cross-table snapshots within the same
        # project).
        if version.asset_id != table_id or version.asset_kind != AssetKind.DATATABLE.value:
            raise HTTPException(status_code=404, detail="Version not found")
        return AssetVersionRead.model_validate(version)


@router.post(
    "/{table_id}/versions/{version_id}/restore",
    response_model=DataTableRead,
)
def restore_table_version(
    table_id: uuid.UUID,
    version_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.asset.manage")),
) -> DataTableRead:
    """Admin-only: restore the datatable's metadata from a past
    snapshot. Writes a fresh ``restored_from_v{N}`` snapshot so
    the history reflects the restore event, and emits an
    ``asset.restored`` DomainEvent."""
    with get_session() as session:
        dt = visible_table_or_none(session, table_id)
        if dt is None:
            raise HTTPException(status_code=404, detail="Table not found")
        verify_project_access(session, dt.project_id, user, capability="asset.read.content")
        verify_project_export_controls(
            session,
            dt.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        branch = branch_for_table_write(session, project_id=dt.project_id)
        try:
            dt = require_branch_owned_table(session, branch, dt, action="restore it")
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        # Fetch the version first so we can fail fast on a
        # cross-table URL swap (version belongs to a different
        # asset) BEFORE the restore service mutates state.
        try:
            version = get_version(session, version_id)
        except AssetVersionNotFoundError as e:
            raise HTTPException(status_code=404, detail=str(e)) from e
        if version.asset_id != table_id or version.asset_kind != AssetKind.DATATABLE.value:
            raise HTTPException(status_code=404, detail="Version not found")
        try:
            restored = restore_datatable_metadata(session, version_id, actor_id=parse_actor(user))
        except RestoreError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        publish_and_persist(
            session,
            build_domain_event(
                verb="asset.restored",
                asset_kind=AssetKind.DATATABLE.value,
                asset_id=restored.id,
                project_id=restored.project_id,
                actor_id=parse_actor(user),
                payload={
                    "version_id": str(version_id),
                    "version_number": int(version.version_number),
                },
            ),
        )
        session.commit()
        session.refresh(restored)
        return DataTableRead.model_validate(restored)


@router.get(
    "/{table_id}/versions/{before_id}/diff/{after_id}",
)
def diff_table_versions(
    table_id: uuid.UUID,
    before_id: uuid.UUID,
    after_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Diff two snapshots of the same datatable. ``before_id`` is
    the older version, ``after_id`` is the newer — swapping them
    reverses the sign of every change. Both versions must belong
    to the URL's table or the endpoint returns 404."""
    with get_session() as session:
        dt = visible_table_or_none(session, table_id)
        if dt is None:
            raise HTTPException(status_code=404, detail="Table not found")
        verify_project_access(session, dt.project_id, user, capability="asset.read.content")
        verify_project_export_controls(
            session,
            dt.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        return build_version_diff_response(
            session,
            asset_id=table_id,
            kind=AssetKind.DATATABLE,
            before_id=before_id,
            after_id=after_id,
        )
