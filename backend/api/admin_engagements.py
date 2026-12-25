"""Read surface for agent engagement plans.

The agent writes plans through ``control_engagement``; these routes let
operators (and a future UI panel) inspect the journey state and its
open-gates punch list without going through chat.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session, verify_project_access
from backend.core.auth.base import AuthUser
from backend.modules.agent_engagements.service import (
    engagement_read,
    get_engagement,
    list_engagements,
)

router = APIRouter(prefix="/admin/engagements", tags=["admin", "engagements"])


@router.get("", response_model=list[dict[str, Any]])
def list_project_engagements(
    project_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.governance.manage")),
) -> list[dict[str, Any]]:
    """Every engagement plan in the project, newest first."""

    with get_session() as session:
        project = verify_project_access(session, project_id, user, capability="agent.use")
        return [
            engagement_read(engagement) for engagement in list_engagements(session, project=project)
        ]


@router.get("/{engagement_id}", response_model=dict[str, Any])
def get_project_engagement(
    engagement_id: uuid.UUID,
    project_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.governance.manage")),
) -> dict[str, Any]:
    """One engagement plan with its stages and gates."""

    with get_session() as session:
        project = verify_project_access(session, project_id, user, capability="agent.use")
        engagement = get_engagement(session, project=project, engagement_id=engagement_id)
        if engagement is None:
            raise HTTPException(status_code=404, detail="Engagement not found")
        return engagement_read(engagement)
