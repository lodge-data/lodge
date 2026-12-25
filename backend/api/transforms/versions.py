"""Transform version history and restore routes."""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.api.transforms.contracts import SnapshotRequest
from backend.api.transforms.helpers import verify_transform_access
from backend.core.auth.base import AuthUser
from backend.models.assets.versions import AssetVersionRead, AssetVersionSummary
from backend.models.transforms import Transform, TransformRead
from backend.modules.assets import AssetKind
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.versions import (
    AssetVersionNotFoundError,
    RestoreError,
    TransformSnapshotError,
    build_version_diff_response,
    count_versions,
    get_version,
    list_versions,
    restore_transform_content,
    snapshot_transform,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/transforms", tags=["transforms"])


@router.post(
    "/{transform_id}/versions",
    response_model=AssetVersionSummary,
    status_code=status.HTTP_201_CREATED,
)
def create_transform_version(
    transform_id: uuid.UUID,
    body: SnapshotRequest | None = None,
    user: AuthUser = Depends(get_current_user),
) -> AssetVersionSummary:
    """Pin a manual snapshot of the transform's current authored state."""
    with get_session() as session:
        t = session.get(Transform, transform_id)
        if t is None:
            raise HTTPException(status_code=404, detail="Transform not found")
        verify_transform_access(session, t, user, "transform.write")
        verify_project_irb_active(
            session,
            t.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            t.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        label = body.label if body is not None else None
        try:
            version = snapshot_transform(
                session,
                t.id,
                label=label,
                actor_id=parse_actor(user),
            )
        except TransformSnapshotError as exc:
            logger.exception("failed to capture manual snapshot for transform %s", t.id)
            raise HTTPException(status_code=500, detail="snapshot failed") from exc
        session.commit()
        session.refresh(version)
        return AssetVersionSummary.model_validate(version)


@router.get(
    "/{transform_id}/versions",
    response_model=list[AssetVersionSummary],
)
def list_transform_versions(
    transform_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(get_current_user),
) -> list[AssetVersionSummary]:
    """List snapshots newest-first."""
    with get_session() as session:
        t = session.get(Transform, transform_id)
        if t is None:
            raise HTTPException(status_code=404, detail="Transform not found")
        verify_transform_access(session, t, user, "asset.read.metadata")
        verify_project_export_controls(
            session,
            t.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        rows = list_versions(session, AssetKind.TRANSFORM, transform_id, limit=limit, offset=offset)
        return [AssetVersionSummary.model_validate(r) for r in rows]


@router.get("/{transform_id}/versions/count")
def count_transform_versions(
    transform_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    with get_session() as session:
        t = session.get(Transform, transform_id)
        if t is None:
            raise HTTPException(status_code=404, detail="Transform not found")
        verify_transform_access(session, t, user, "asset.read.metadata")
        verify_project_export_controls(
            session,
            t.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        return {"count": count_versions(session, AssetKind.TRANSFORM, transform_id)}


@router.get(
    "/{transform_id}/versions/{version_id}",
    response_model=AssetVersionRead,
)
def read_transform_version(
    transform_id: uuid.UUID,
    version_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> AssetVersionRead:
    """Fetch the full snapshot payload for one version."""
    with get_session() as session:
        t = session.get(Transform, transform_id)
        if t is None:
            raise HTTPException(status_code=404, detail="Transform not found")
        verify_transform_access(session, t, user, "asset.read.content")
        verify_project_export_controls(
            session,
            t.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        try:
            version = get_version(session, version_id)
        except AssetVersionNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if version.asset_id != transform_id or version.asset_kind != AssetKind.TRANSFORM.value:
            raise HTTPException(status_code=404, detail="Version not found")
        return AssetVersionRead.model_validate(version)


@router.get(
    "/{transform_id}/versions/{before_id}/diff/{after_id}",
)
def diff_transform_versions(
    transform_id: uuid.UUID,
    before_id: uuid.UUID,
    after_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Diff two snapshots of the same transform."""
    with get_session() as session:
        t = session.get(Transform, transform_id)
        if t is None:
            raise HTTPException(status_code=404, detail="Transform not found")
        verify_transform_access(session, t, user, "asset.read.content")
        verify_project_export_controls(
            session,
            t.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        return build_version_diff_response(
            session,
            asset_id=transform_id,
            kind=AssetKind.TRANSFORM,
            before_id=before_id,
            after_id=after_id,
        )


@router.post(
    "/{transform_id}/versions/{version_id}/restore",
    response_model=TransformRead,
)
def restore_transform_version(
    transform_id: uuid.UUID,
    version_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> TransformRead:
    """Revert the transform's content to a past snapshot."""
    with get_session() as session:
        t = session.get(Transform, transform_id)
        if t is None:
            raise HTTPException(status_code=404, detail="Transform not found")
        verify_transform_access(session, t, user, "transform.restore")
        verify_project_irb_active(
            session,
            t.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            t.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        try:
            version = get_version(session, version_id)
        except AssetVersionNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if version.asset_id != transform_id or version.asset_kind != AssetKind.TRANSFORM.value:
            raise HTTPException(status_code=404, detail="Version not found")

        try:
            restored = restore_transform_content(session, version_id, actor_id=parse_actor(user))
        except RestoreError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        publish_and_persist(
            session,
            build_domain_event(
                verb="asset.restored",
                asset_kind=AssetKind.TRANSFORM.value,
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
        logger.info(
            "Restored transform %s from version %s (v%d), actor=%s",
            transform_id,
            version_id,
            version.version_number,
            parse_actor(user),
        )
        return TransformRead.model_validate(restored)
