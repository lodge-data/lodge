"""Connector sync preview and triage routes."""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import update
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_or_404,
    get_session,
    get_visible_or_404,
    parse_actor,
    verify_project_access,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import main_owned_clause
from backend.core.project_branches.runtime import current_project_branch_argument
from backend.models.assets.sync_previews import ConnectorSyncPreview, ConnectorSyncPreviewRead
from backend.models.connectors.configs import ConnectorConfig
from backend.models.documents.documents import Document

router = APIRouter()
logger = logging.getLogger(__name__)


@router.post(
    "/{connector_id}/preview-sync",
    status_code=status.HTTP_202_ACCEPTED,
)
def create_sync_preview(
    connector_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Kick off an async sync preview. Returns a preview_id for polling."""
    from backend.workers.ingest import compute_connector_preview

    with get_session() as session:
        connector = get_visible_or_404(
            session, ConnectorConfig, connector_id, detail="Connector not found"
        )
        verify_project_access(session, connector.project_id, user, capability="connector.read")
        verify_project_irb_active(
            session,
            connector.project_id,
            operation=ProjectPolicyOperation.WORKSPACE_SYNC,
        )
        verify_project_export_controls(
            session,
            connector.project_id,
            user,
            operation=ProjectPolicyOperation.WORKSPACE_SYNC,
        )
        if connector.status == "disconnected":
            raise HTTPException(status_code=400, detail="Connector is disconnected")

        from backend.core.connectors.security.accounts import load_connector_credentials

        load_connector_credentials(session, connector, actor_id=user.user_id)

        preview = ConnectorSyncPreview(
            connector_config_id=connector_id,
            requested_by=parse_actor(user),
            status="pending",
        )
        session.add(preview)
        session.commit()
        session.refresh(preview)
        preview_id = preview.id

    compute_connector_preview.send(
        preview_id=str(preview_id),
        connector_id=str(connector_id),
        project_branch_id=current_project_branch_argument(),
    )
    logger.info("Enqueued sync preview %s for connector %s", preview_id, connector_id)
    return {"preview_id": str(preview_id), "status": "pending"}


@router.post("/{connector_id}/failed-to-skipped")
def mark_failed_as_skipped(
    connector_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Bulk-convert all failed Documents in the connector's project to skipped_permanent."""
    with get_session() as session:
        connector = get_visible_or_404(
            session, ConnectorConfig, connector_id, detail="Connector not found"
        )
        verify_project_access(session, connector.project_id, user, capability="connector.read")
        verify_project_irb_active(
            session,
            connector.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            connector.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        project_id = connector.project_id

        if current_project_branch_id() is not None:
            # The bulk-DML guard silently narrows the UPDATE below to rows this
            # branch owns, so Main-owned failures would be reported as marked
            # while staying failed. Forking hundreds of documents for a
            # maintenance sweep is the wrong shape, so say what cannot be done
            # instead of reporting a count that isn't true.
            main_owned = len(
                session.scalars(
                    select(Document.id).where(
                        col(Document.project_id) == project_id,
                        col(Document.processing_status) == "failed",
                        main_owned_clause(Document),
                    )
                ).all()
            )
            if main_owned:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"{main_owned} failed documents in this project are owned by "
                        "Main and cannot be changed from a branch. Switch to Main to "
                        "mark them skipped."
                    ),
                )

        result = session.exec(
            update(Document)
            .where(
                Document.project_id == project_id,
                col(Document.processing_status) == "failed",
            )
            .values(processing_status="skipped_permanent")
        )
        session.commit()
        count = result.rowcount or 0

    logger.info(
        "Admin/user %s marked %d failed documents as skipped_permanent in project %s",
        user.user_id,
        count,
        project_id,
    )
    return {"marked": count, "project_id": str(project_id)}


@router.get("/{connector_id}/preview-sync/{preview_id}")
def get_sync_preview(
    connector_id: uuid.UUID,
    preview_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Poll a sync preview's status + result when complete."""
    with get_session() as session:
        connector = get_visible_or_404(
            session, ConnectorConfig, connector_id, detail="Connector not found"
        )
        verify_project_access(session, connector.project_id, user, capability="connector.read")
        verify_project_export_controls(
            session,
            connector.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        preview = get_or_404(session, ConnectorSyncPreview, preview_id, detail="Preview not found")
        if preview.connector_config_id != connector_id:
            raise HTTPException(status_code=404, detail="Preview not found")
        return ConnectorSyncPreviewRead.model_validate(preview).model_dump(mode="json")
