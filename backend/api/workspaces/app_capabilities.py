"""App Workspace access to explicitly exposed agent capabilities."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.agent.capability_catalog import HiddenArgumentError
from backend.core.auth.base import AuthUser
from backend.core.spreadsheets.workbook_action_budget import validate_workbook_action_shape
from backend.core.spreadsheets.workbook_action_types import SpreadsheetActionError
from backend.models.workspaces.app_capabilities import AppCapabilityRequest
from backend.modules.app_workspaces.capabilities import (
    build_app_capability_catalog,
    call_app_capability,
)
from backend.modules.modeling.inference import ModelInferenceError

router = APIRouter(prefix="/app-workspaces", tags=["app-workspaces"])


@router.post("/capabilities")
async def app_capabilities(
    body: AppCapabilityRequest,
    project_id: uuid.UUID = Query(...),
    user: AuthUser = Depends(get_current_user),
) -> Any:
    """List, describe, or call the app-safe subset of agent capabilities."""

    with get_session() as session:
        verify_project_capability(session, project_id, user, "app.read")
        verify_project_irb_active(
            session,
            project_id,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
    user_id = parse_actor(user)
    catalog = build_app_capability_catalog(
        get_session,
        project_id,
        user_id=user_id,
        auth_user=user,
    )
    if body.action == "capabilities":
        return catalog.summaries()
    try:
        if body.action == "describe":
            return catalog.describe(body.name or "")
        if body.name == "query_spreadsheet_workspace":
            validate_workbook_action_shape(body.arguments)
        result = await call_app_capability(
            catalog,
            name=body.name or "",
            arguments=body.arguments,
            user_id=user_id,
        )
        if (
            body.name == "query_spreadsheet_workspace"
            and isinstance(result, dict)
            and result.get("code") == "spreadsheet_read_limit"
        ):
            raise HTTPException(status_code=422, detail=result["error"])
        return result
    except HiddenArgumentError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except SpreadsheetActionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"App capability not found: {body.name}",
        ) from exc
    except ModelInferenceError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message},
        ) from exc


__all__ = ["router"]
