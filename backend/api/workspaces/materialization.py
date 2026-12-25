"""Registry-driven workspace materialization endpoints."""

from __future__ import annotations

import uuid
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, field_validator

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_asset_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.auth.base import AuthUser
from backend.core.workspace_materialization import (
    WorkspaceMaterializationConflictError,
    WorkspaceMaterializationModeError,
    WorkspaceMaterializationNotFoundError,
    materialize_workspace,
)
from backend.modules.assets import AssetKind

router = APIRouter(prefix="/workspaces", tags=["workspace-materialization"])


class WorkspaceMaterializeBody(BaseModel):
    target_asset_kind: str
    target_mode: Optional[Literal["commit_existing", "create_asset"]] = None
    target_asset_id: Optional[uuid.UUID] = None
    workspace_version_id: Optional[uuid.UUID] = None
    options: dict[str, Any] = Field(default_factory=dict)

    @field_validator("target_asset_kind")
    @classmethod
    def _validate_target_asset_kind(cls, value: str) -> str:
        try:
            return AssetKind(value).value
        except ValueError as exc:
            raise ValueError(f"target_asset_kind is not registered: {value!r}") from exc


class WorkspaceMaterializeResponse(BaseModel):
    asset_kind: str
    asset_id: uuid.UUID
    target_mode: str
    transaction_id: Optional[uuid.UUID] = None
    workspace_version_id: Optional[uuid.UUID] = None
    materialization_id: Optional[uuid.UUID] = None
    event_id: Optional[uuid.UUID] = None
    metadata: dict[str, Any] = Field(default_factory=dict)


@router.post(
    "/{workspace_kind}/{workspace_id}/materialize",
    response_model=WorkspaceMaterializeResponse,
    status_code=status.HTTP_200_OK,
)
def materialize_workspace_endpoint(
    workspace_kind: str,
    workspace_id: uuid.UUID,
    body: WorkspaceMaterializeBody,
    user: AuthUser = Depends(get_current_user),
) -> WorkspaceMaterializeResponse:
    """Materialize a workspace via its registry-declared contract."""

    from backend.core.registry import get_workspace_module_by_kind

    with get_session() as session:
        module = get_workspace_module_by_kind(workspace_kind)
        if module is None:
            raise HTTPException(status_code=404, detail="Workspace kind not found")
        project_id = module.project_resolver(session, workspace_id, user)
        # One gate for every registered workspace kind, exactly as the role gate
        # was. Materialising is a write to the workspace asset; ASSET_MATERIALIZE
        # below is the compliance classification, not a separate authority --
        # transforms/core.py pairs that operation with transform.write the same
        # way. Whether each kind should instead take its own capability
        # (app.write, ontology.workspace.write) is a narrowing, so it is left open.
        verify_asset_capability(
            session,
            project_id=project_id,
            asset_kind=module.kind,
            asset_id=workspace_id,
            user=user,
            required_capability="asset.write.content",
            detail="Workspace not found",
        )
        if body.target_mode == "commit_existing" and body.target_asset_id is not None:
            verify_asset_capability(
                session,
                project_id=project_id,
                asset_kind=body.target_asset_kind,
                asset_id=body.target_asset_id,
                user=user,
                required_capability="asset.write.content",
                detail="Target asset not found",
            )
        verify_project_irb_active(
            session,
            project_id,
            operation=ProjectPolicyOperation.ASSET_MATERIALIZE,
        )
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_MATERIALIZE,
        )
        try:
            result = materialize_workspace(
                session,
                workspace_kind=workspace_kind,
                workspace_id=workspace_id,
                actor_id=parse_actor(user),
                target_asset_kind=AssetKind(body.target_asset_kind),
                target_mode=body.target_mode,
                target_asset_id=body.target_asset_id,
                workspace_version_id=body.workspace_version_id,
                options=body.options,
            )
        except WorkspaceMaterializationNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except WorkspaceMaterializationConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except WorkspaceMaterializationModeError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        session.commit()
        return WorkspaceMaterializeResponse(
            asset_kind=result.asset_kind.value,
            asset_id=result.asset_id,
            target_mode=result.target_mode,
            transaction_id=result.transaction_id,
            workspace_version_id=result.workspace_version_id,
            materialization_id=result.materialization_id,
            event_id=result.event_id,
            metadata=dict(result.metadata),
        )


__all__ = ["router"]
