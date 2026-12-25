"""Project Ontology Studio identity, personal views, and validation.

The legacy URL family remains valid. Opening Studio creates no asset;
project permissions and the active branch govern the ontology itself.
"""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_access,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.models.workspaces.ontology import (
    OntologyWorkspace,
    OntologyWorkspaceCreate,
    OntologyWorkspaceRead,
    OntologyWorkspaceUpdate,
)
from backend.modules.ontology.validation_report import build_ontology_validation_report

router = APIRouter(prefix="/ontology-workspaces", tags=["ontology-workspaces"])
logger = logging.getLogger(__name__)


class OntologyValidationIssue(BaseModel):
    severity: str
    code: str
    kind: str
    subject: str
    detail: str


class OntologyValidationReportRead(BaseModel):
    generated_at: str
    counts: dict[str, int]
    issues: list[OntologyValidationIssue]
    ok: bool


def _to_read(row: OntologyWorkspace) -> OntologyWorkspaceRead:
    return OntologyWorkspaceRead.model_validate(row, from_attributes=True)


def get_workspace_row(
    session,
    workspace_id: uuid.UUID,
    user: AuthUser,
    required_capability: str = "ontology.schema.read",
) -> OntologyWorkspace:
    """Shared with ``ontology_operate``, which serves the same prefix."""
    from backend.modules.ontology.studio import studio_view

    return studio_view(session, workspace_id, user, required_capability)


@router.post(
    "",
    response_model=OntologyWorkspaceRead,
    status_code=status.HTTP_201_CREATED,
    deprecated=True,
    responses={410: {"description": "Open the project's Data Map instead"}},
)
def create_ontology_workspace(
    body: OntologyWorkspaceCreate,
    user: AuthUser = Depends(get_current_user),
) -> OntologyWorkspaceRead:
    with get_session() as session:
        verify_project_capability(session, body.project_id, user, "ontology.workspace.read")
    raise HTTPException(
        status_code=410,
        detail="The Data Map belongs to the project. Open it from the project sidebar.",
    )


@router.get("", response_model=list[OntologyWorkspaceRead])
def list_ontology_workspaces(
    project_id: uuid.UUID = Query(...),
    include_archived: bool = Query(default=False),
    user: AuthUser = Depends(get_current_user),
) -> list[OntologyWorkspaceRead]:
    with get_session() as session:
        row = get_workspace_row(session, project_id, user, "ontology.workspace.read")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        return [_to_read(row)]


@router.get("/{workspace_id}", response_model=OntologyWorkspaceRead)
def get_ontology_workspace(
    workspace_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> OntologyWorkspaceRead:
    with get_session() as session:
        row = get_workspace_row(session, workspace_id, user, "ontology.workspace.read")
        verify_project_export_controls(
            session,
            row.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        return _to_read(row)


@router.patch("/{workspace_id}", response_model=OntologyWorkspaceRead)
def update_ontology_workspace(
    workspace_id: uuid.UUID,
    body: OntologyWorkspaceUpdate,
    user: AuthUser = Depends(get_current_user),
) -> OntologyWorkspaceRead:
    if body.name is not None or body.description is not None:
        raise HTTPException(422, "The Data Map belongs to the project and cannot be renamed")
    from backend.modules.ontology.studio import save_private_view

    with get_session() as session:
        row = get_workspace_row(session, workspace_id, user, "ontology.workspace.read")
        verify_project_export_controls(
            session,
            row.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        if body.settings_json is not None:
            row = save_private_view(session, row.project_id, user, body.settings_json)
            session.commit()
        return _to_read(row)


@router.delete(
    "/{workspace_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    deprecated=True,
    responses={410: {"description": "The Data Map is a project tool"}},
)
def delete_ontology_workspace(
    workspace_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> None:
    with get_session() as session:
        get_workspace_row(session, workspace_id, user, "ontology.workspace.read")
    raise HTTPException(410, "The Data Map belongs to the project and cannot be deleted")


@router.get("/{workspace_id}/validation", response_model=OntologyValidationReportRead)
def get_ontology_workspace_validation(
    workspace_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> OntologyValidationReportRead:
    with get_session() as session:
        row = get_workspace_row(session, workspace_id, user)
        project = verify_project_access(
            session, row.project_id, user, capability="ontology.workspace.read"
        )
        verify_project_export_controls(
            session,
            row.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        report = build_ontology_validation_report(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
        )
        return OntologyValidationReportRead.model_validate(report)
