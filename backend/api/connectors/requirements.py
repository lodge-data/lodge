"""Check step access without exposing credentials or executing the step."""

import uuid

from fastapi import APIRouter, Depends, HTTPException

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_access,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.core.connectors.security.grants import supported_actions
from backend.core.connectors.security.requirements import (
    ConnectionRequirement,
    require_step_connection,
)

router = APIRouter()


class StepConnectionCheck(ConnectionRequirement):
    project_id: uuid.UUID
    connector_id: uuid.UUID | None = None


@router.post("/check-access")
def check_step_access(
    body: StepConnectionCheck, user: AuthUser = Depends(get_current_user)
) -> dict:
    with get_session() as session:
        verify_project_capability(session, body.project_id, user, "connector.read")
        project = verify_project_access(session, body.project_id, user, capability="connector.read")
        verify_project_export_controls(
            session,
            body.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        if not body.actions or not set(body.actions) <= set(supported_actions(body.connector_type)):
            raise HTTPException(422, "Choose supported connection permissions.")
        from backend.core.connectors.sources import SourceRegistry
        from backend.core.connectors.sources.registry import SourceRegistryError

        try:
            SourceRegistry.get(body.connector_type)
        except SourceRegistryError as exc:
            raise HTTPException(422, "Unknown connection type.") from exc
        requirement = ConnectionRequirement(
            **body.model_dump(include={"connector_type", "actions", "background"})
        )
        connector = require_step_connection(
            session,
            requirement=requirement,
            project_id=project.id,
            tenant_id=project.tenant_id,
            actor_id=user.user_id,
            connector_id=body.connector_id,
        )
        return {"connector_id": str(connector.id), "display_name": connector.display_name}
