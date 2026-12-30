"""
Connector management endpoints.

OAuth handshake for new connectors lives in `api/connectors/oauth.py`
and handles any provider (Drive, OneDrive, and future adds) via a
generic /api/connectors/oauth/{type}/authorize | callback flow.

Everything else on this router is the listing, preview, disconnect, and
small utility operations that are type-agnostic. A connection never syncs
on its own: data enters only through runs of pipelines that use it.
The PATCH/credentials and purge routes live in sibling modules to keep
this compatibility facade small.
"""

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlmodel import col

from backend.api.auth import get_current_user
from backend.api.connectors.account_identity import router as account_identity_router
from backend.api.connectors.credentials import router as credentials_router
from backend.api.connectors.credentials_status import router as credentials_status_router
from backend.api.connectors.database_tables import router as database_tables_router
from backend.api.connectors.disconnect import disconnect_connection
from backend.api.connectors.drive import router as drive_router
from backend.api.connectors.login_requests import router as login_requests_router
from backend.api.connectors.pipelines import router as pipelines_router
from backend.api.connectors.preview import router as preview_router
from backend.api.connectors.purge import router as purge_router
from backend.api.connectors.requirements import router as requirements_router
from backend.api.connectors.schemas import (
    ConnectorCredentialsRotation,
    ConnectorPurgeDataRequest,
    ConnectorUpdate,
    GenericConnectorCreate,
)
from backend.api.connectors.setup import router as setup_router
from backend.api.connectors.slack_interactions import router as slack_interactions_router
from backend.api.connectors.switch_account import router as switch_account_router
from backend.api.connectors.sync_history import router as sync_history_router
from backend.api.connectors.sync_schedules import router as sync_schedules_router
from backend.api.connectors.twilio import router as twilio_router
from backend.api.connectors.update import router as update_router
from backend.api.connectors.webhooks import router as webhooks_router
from backend.api.connectors.whatsapp import router as whatsapp_router
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.core.connectors.reads import connector_read, connector_reads
from backend.core.connectors.security.accounts import require_connection_visible
from backend.core.connectors.security.resource_ids import FOLDER_ID_RE as _FOLDER_ID_RE
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.connectors.configs import ConnectorConfig, ConnectorConfigRead

router = APIRouter(prefix="/connectors", tags=["connectors"])

router.include_router(requirements_router)
router.include_router(database_tables_router)
router.include_router(webhooks_router)
router.include_router(twilio_router)
router.include_router(slack_interactions_router)
router.include_router(whatsapp_router)
router.include_router(setup_router)
router.include_router(switch_account_router)
router.include_router(account_identity_router)
router.include_router(login_requests_router)
# Before ``/{connector_id}``, which would otherwise claim ``/sync-schedules``.
router.include_router(sync_schedules_router)

logger = logging.getLogger(__name__)


@router.post("", response_model=ConnectorConfigRead)
def create_connector(
    body: GenericConnectorCreate,
    user: AuthUser = Depends(get_current_user),
) -> ConnectorConfigRead:
    from backend.api.connectors.create import create_connector_in_session

    with get_session() as session:
        connector = create_connector_in_session(session, body, user)
        session.commit()
        session.refresh(connector)
        return connector_read(session, connector)


@router.get("", response_model=list[ConnectorConfigRead])
def list_connectors(
    project_id: uuid.UUID = Query(...),
    user: AuthUser = Depends(get_current_user),
) -> list[ConnectorConfigRead]:
    """List all connectors for a project."""
    from sqlmodel import select

    with get_session() as session:
        # Names the authority rather than asking "has any role at all". Same
        # population: ``connector.read`` is read-grade, so every built-in role
        # holds it, and a caller who resolves to nothing still gets the same 404.
        # What changes is that the capability is enforced somewhere instead of
        # being a word in the catalog no gate checks -- which is the failure that
        # killed ``role_templates`` in migration 0270.
        verify_project_capability(session, project_id, user, "connector.read")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        connectors = session.exec(
            select(ConnectorConfig)
            .where(ConnectorConfig.project_id == project_id)
            .order_by(col(ConnectorConfig.created_at).desc())
        ).all()
        views = connector_reads(session, list(connectors))
        visible = []
        for connector in connectors:
            try:
                require_connection_visible(session, connector, actor_id=user.user_id)
            except HTTPException:
                continue
            visible.append(views[connector.id])
        return visible


@router.get("/{connector_id}", response_model=ConnectorConfigRead)
def get_connector(
    connector_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> ConnectorConfigRead:
    """Get a single connector's status."""
    with get_session() as session:
        connector = visible_scoped_row_or_none(session, ConnectorConfig, connector_id)
        if connector is None:
            raise HTTPException(status_code=404, detail="Connector not found")
        # ``detail`` matches the not-found message above deliberately. The route
        # already answers 404 for an id that does not exist; if the gate answered
        # with a different message for an id that exists in a project the caller
        # cannot reach, the pair of messages would distinguish the two and the
        # 404 would stop being anti-enumeration.
        verify_project_capability(
            session,
            connector.project_id,
            user,
            "connector.read",
            detail="Connector not found",
        )
        verify_project_export_controls(
            session,
            connector.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        require_connection_visible(session, connector, actor_id=user.user_id)
        return connector_read(session, connector)


@router.delete("/{connector_id}", status_code=status.HTTP_204_NO_CONTENT)
def disconnect_connector(
    connector_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> None:
    """Disconnect and remove a connector. Credentials are deleted."""
    with get_session() as session:
        # A branch that already forked this connector holds it under a new id,
        # so a raw get would report the operator's own working copy missing.
        connector = visible_scoped_row_or_none(session, ConnectorConfig, connector_id)
        if connector is None:
            raise HTTPException(status_code=404, detail="Connector not found")
        disconnect_connection(session, connector, user)
        session.commit()
        logger.info("Deleted connector %s", connector_id)


router.include_router(drive_router)
router.include_router(preview_router)
router.include_router(update_router)
router.include_router(credentials_router)
router.include_router(credentials_status_router)
router.include_router(purge_router)
router.include_router(sync_history_router)
router.include_router(pipelines_router)

__all__ = [
    "ConnectorCredentialsRotation",
    "ConnectorPurgeDataRequest",
    "ConnectorUpdate",
    "GenericConnectorCreate",
    "router",
    "_FOLDER_ID_RE",
]
