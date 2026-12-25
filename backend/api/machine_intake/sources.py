"""Machine telemetry receive endpoints: health, gateway tokens, recent rejections.

Creating, configuring and removing machine telemetry goes through the ordinary
connector API (connector type ``machine_telemetry``). These routes cover what
only a receive endpoint has.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select as sa_select
from sqlmodel import col

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.api.machine_intake.schemas import (
    EndpointHealthRead,
    EndpointRead,
    GatewayTokenIssued,
    RejectedMessageRead,
)
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ops.audit_log import record_event
from backend.models.base import utcnow
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.machine_intake import MachineRawEnvelope
from backend.modules.machine_intake.config import IntakeMapping, parse_mapping
from backend.modules.machine_intake.profiles import machine_cell_profile
from backend.modules.machine_intake.sources import (
    CONNECTOR_TYPE,
    endpoint_for,
    ensure_endpoint,
    health_summary,
    rotate_token,
    telemetry_config,
)

router = APIRouter()
INGEST_PATH = "/api/machine-intake/ingest"
#: How far back the recent-rejection list looks in the raw ledger.
REJECTION_WINDOW = timedelta(hours=24)
_NOT_FOUND = "Connector not found"


def _connector_or_404(session: Any, connector_id: uuid.UUID) -> ConnectorConfig:
    connector = session.get(ConnectorConfig, connector_id)
    if connector is None or connector.connector_type != CONNECTOR_TYPE:
        raise HTTPException(status.HTTP_404_NOT_FOUND, _NOT_FOUND)
    return connector


def _readable(
    session: Any, connector_id: uuid.UUID, user: AuthUser
) -> tuple[ConnectorConfig, frozenset[str]]:
    """The connector and the caller's capabilities on its project."""

    connector = _connector_or_404(session, connector_id)
    authz = verify_project_capability(
        session, connector.project_id, user, "connector.read", detail=_NOT_FOUND
    )
    verify_project_export_controls(
        session, connector.project_id, user, operation=ProjectPolicyOperation.ASSET_READ_METADATA
    )
    return connector, frozenset(authz.capabilities)


def _writable(session: Any, connector_id: uuid.UUID, user: AuthUser) -> ConnectorConfig:
    connector = _connector_or_404(session, connector_id)
    verify_project_capability(
        session, connector.project_id, user, "asset.write.content", detail=_NOT_FOUND
    )
    verify_project_export_controls(
        session, connector.project_id, user, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
    )
    return connector


@router.get("/default-mapping", response_model=IntakeMapping)
def default_mapping(user: AuthUser = Depends(get_current_user)) -> IntakeMapping:
    """The stream mapping a new machine telemetry connector starts from: Sparkplug
    machine state and telemetry plus MES work order, production and quality events.
    Copy it into the connector's ``mapping`` config and edit it."""

    return parse_mapping(machine_cell_profile())


@router.get("/connectors/{connector_id}/endpoint", response_model=EndpointRead)
def get_machine_telemetry_endpoint(
    connector_id: uuid.UUID, user: AuthUser = Depends(get_current_user)
) -> EndpointRead:
    """Where gateways send this connector's messages, and its live receiving health."""

    with get_session() as session:
        connector, capabilities = _readable(session, connector_id, user)
        with tenant_scope(connector.tenant_id):
            endpoint = ensure_endpoint(session, connector)
            session.commit()
            transport = telemetry_config(connector.config_json).transport
            return EndpointRead(
                connector_id=connector.id,
                ingest_path=INGEST_PATH,
                health=EndpointHealthRead(**health_summary(endpoint, transport=transport)),
                # The token route checks this itself; the flag only saves offering a
                # button the caller cannot use.
                can_issue_token="asset.write.content" in capabilities,
            )


@router.post("/connectors/{connector_id}/token", response_model=GatewayTokenIssued)
def issue_machine_telemetry_token(
    connector_id: uuid.UUID, user: AuthUser = Depends(get_current_user)
) -> GatewayTokenIssued:
    """Issue the gateway token for HTTPS push. Any previous token stops working at
    once. The token is returned only in this response."""

    with get_session() as session:
        connector = _writable(session, connector_id, user)
        with tenant_scope(connector.tenant_id):
            endpoint = ensure_endpoint(session, connector)
            token = rotate_token(endpoint)
            session.add(endpoint)
            # The previous token stops working here, so who issued this one is recorded.
            record_event(
                session=session,
                event_type="machine_telemetry.gateway_token.issue",
                actor=user,
                target_type="connector",
                target_id=str(connector.id),
                details={"token_prefix": endpoint.token_prefix},
                required=True,
            )
            session.commit()
            return GatewayTokenIssued(
                connector_id=connector.id,
                token=token,
                token_prefix=endpoint.token_prefix,
                ingest_path=INGEST_PATH,
            )


@router.get("/connectors/{connector_id}/rejections", response_model=list[RejectedMessageRead])
def list_machine_telemetry_rejections(
    connector_id: uuid.UUID,
    limit: int = Query(20, ge=1, le=100),
    user: AuthUser = Depends(get_current_user),
) -> list[RejectedMessageRead]:
    """Messages from the last 24 hours that were ignored or rejected, newest first."""

    with get_session() as session:
        connector, _capabilities = _readable(session, connector_id, user)
        with tenant_scope(connector.tenant_id):
            endpoint = endpoint_for(session, connector)
            if endpoint is None:
                return []
            rows = session.execute(
                sa_select(
                    col(MachineRawEnvelope.received_at),
                    col(MachineRawEnvelope.topic),
                    col(MachineRawEnvelope.transport),
                    col(MachineRawEnvelope.disposition),
                    col(MachineRawEnvelope.rejection_code),
                )
                .where(col(MachineRawEnvelope.source_id) == endpoint.id)
                .where(col(MachineRawEnvelope.received_at) >= utcnow() - REJECTION_WINDOW)
                .where(col(MachineRawEnvelope.disposition) != "accepted")
                .order_by(col(MachineRawEnvelope.received_at).desc())
                .limit(limit)
            ).all()
            return [
                RejectedMessageRead(
                    received_at=received_at,
                    topic=topic,
                    transport=transport,
                    disposition=disposition,
                    code=code or "unknown",
                )
                for received_at, topic, transport, disposition, code in rows
            ]
