"""The pipelines that bring a connection's data in: list them, or create one.

A connection holds only credentials; data enters through runs of pipelines
whose sync steps use it. The connection page lists those pipelines, limited to
the ones the viewer can see, and creates one when a person asks.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlmodel import Session, col

from backend.api.auth import get_current_user
from backend.api.auth.tenant_capabilities import require_project_confined_tenant_capability
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.api.managed_pipelines.helpers import _filter_definition_audience, _to_http_error
from backend.core.auth.base import AuthUser
from backend.core.connectors.security.accounts import require_connection_visible
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines import ManagedPipelineDefinition
from backend.modules.managed_pipelines import (
    ManagedPipelineConflictError,
    ManagedPipelineNotFoundError,
    ManagedPipelineValidationError,
    list_pipeline_definitions,
)
from backend.modules.managed_pipelines.connector_pipelines import create_connection_pipeline
from backend.modules.managed_pipelines.connector_pipelines.repository import syncs_connector

router = APIRouter()


class ConnectorPipelineUse(BaseModel):
    """One pipeline whose enabled sync step uses the connection."""

    id: uuid.UUID
    name: str
    triggers_enabled: bool


class ConnectorPipelineCreate(BaseModel):
    """Name for the new pipeline; its Library folder comes from the creation header."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=256)


def _visible_connector(session: Session, connector_id: uuid.UUID) -> ConnectorConfig:
    connector = visible_scoped_row_or_none(session, ConnectorConfig, connector_id)
    if connector is None:
        raise HTTPException(status_code=404, detail="Connector not found")
    return connector


@router.get("/{connector_id}/pipelines", response_model=list[ConnectorPipelineUse])
def list_connector_pipelines(
    connector_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> list[ConnectorPipelineUse]:
    """The pipelines the caller can see that sync this connection, most recently changed first."""
    with get_session() as session:
        connector = _visible_connector(session, connector_id)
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
        project = verify_project_access(
            session, connector.project_id, user, capability="pipeline.read"
        )
        definitions = list_pipeline_definitions(
            session,
            project=project,
            where=syncs_connector(col(ManagedPipelineDefinition.id), connector.id),
        )
        if not definitions:
            return []
        return [
            ConnectorPipelineUse(
                id=definition.id,
                name=definition.name,
                triggers_enabled=definition.triggers_enabled,
            )
            for definition in _filter_definition_audience(session, project, definitions, user)
        ]


@router.post(
    "/{connector_id}/pipelines",
    response_model=ConnectorPipelineUse,
    status_code=status.HTTP_201_CREATED,
)
def create_connector_pipeline(
    connector_id: uuid.UUID,
    body: ConnectorPipelineCreate,
    user: AuthUser = Depends(require_project_confined_tenant_capability("tenant.pipeline.manage")),
) -> ConnectorPipelineUse:
    """Create a pipeline that brings this connection's data in, where the caller chose.

    It holds the connection's sync step and the start that reads what the
    connection receives. Nothing creates one without a person asking.
    """
    with get_session() as session:
        connector = _visible_connector(session, connector_id)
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
        project = verify_project_access(
            session, connector.project_id, user, capability="pipeline.read"
        )
        try:
            definition = create_connection_pipeline(
                session,
                project=project,
                connector=connector,
                name=body.name,
                actor_id=parse_actor(user),
            )
        except (
            ManagedPipelineConflictError,
            ManagedPipelineValidationError,
            ManagedPipelineNotFoundError,
        ) as exc:
            raise _to_http_error(exc) from exc
        session.commit()
        return ConnectorPipelineUse(
            id=definition.id, name=definition.name, triggers_enabled=definition.triggers_enabled
        )
