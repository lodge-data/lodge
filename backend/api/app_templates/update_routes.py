"""App template install routes: list a project's installs, preview and apply an update.

Listing needs ``app.read`` on the project and shows only installs whose app
the caller can see. Previewing and applying an update need ``app.write`` on the
installed app itself (its editors only), and run on Main. Applying also needs
the create authority of every kind the update creates and the write authority
of every kind it changes, checked before anything is written.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlmodel import Session

from backend.api.app_templates.guards import (
    CREATE_AUTHORITY,
    refuse,
    require_create_authority,
    require_main,
    target_project,
)
from backend.api.app_templates.update_schemas import (
    AppTemplateInstallList,
    AppTemplateInstallSummary,
    AppTemplateUpdateApply,
    AppTemplateUpdatePreview,
    AppTemplateUpdateRequest,
    AppTemplateUpdateResult,
)
from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_asset_capability,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.auth.base import AuthUser
from backend.core.authz.resolver import ProjectAuthz
from backend.models.app_templates import AppTemplateInstall
from backend.models.projects.projects import Project
from backend.modules.app_templates import (
    AppTemplateError,
    AppTemplateNotFound,
    InstallBindings,
    UpdatePlan,
    UpdateResolutions,
    execute_update,
    list_installs,
    load_install,
    plan_update,
)
from backend.modules.app_templates.app_merge import FileResolution
from backend.modules.app_templates.update_plan import takes_template
from backend.modules.assets import AssetKind

router = APIRouter(tags=["app-templates"])

_UPDATE_ACTION = "This update"
_APP_GONE = "The installed app no longer exists."


@router.get("/projects/{project_id}/app-template-installs", response_model=AppTemplateInstallList)
def list_app_template_installs(
    project_id: uuid.UUID,
    app_workspace_id: uuid.UUID | None = Query(
        default=None, description="Only the install of this app, when it came from a template."
    ),
    user: AuthUser = Depends(get_current_user),
) -> AppTemplateInstallList:
    """Apps installed from templates in this project, with whether each has an update."""
    with get_session() as session:
        verify_project_capability(session, project_id, user, "app.read")
        verify_project_export_controls(
            session, project_id, user, operation=ProjectPolicyOperation.ASSET_READ_METADATA
        )
        project = target_project(session, project_id)
        return AppTemplateInstallList(
            installs=[
                AppTemplateInstallSummary.model_validate(item)
                for item in list_installs(session, project, app_workspace_id=app_workspace_id)
            ]
        )


def _install(
    session: Session, project_id: uuid.UUID, install_id: uuid.UUID, *, lock: bool
) -> tuple[AppTemplateInstall, uuid.UUID]:
    """The install and its app's id; 404 when either is gone."""
    try:
        install = load_install(session, project_id, install_id, lock=lock)
    except AppTemplateNotFound as exc:
        refuse(exc)
    if install.app_workspace_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_APP_GONE)
    return install, install.app_workspace_id


def _plan(
    session: Session, install: AppTemplateInstall, project: Project, body: AppTemplateUpdateRequest
) -> UpdatePlan:
    try:
        return plan_update(
            session,
            install=install,
            target=project,
            to_version=body.to_version,
            answers=InstallBindings(
                entity_types=body.entity_types, relationship_types=body.relationship_types
            ),
        )
    except (AppTemplateError, AppTemplateNotFound) as exc:
        refuse(exc)


@router.post(
    "/projects/{project_id}/app-template-installs/{install_id}/update/preview",
    response_model=AppTemplateUpdatePreview,
)
def preview_app_template_update(
    project_id: uuid.UUID,
    install_id: uuid.UUID,
    body: AppTemplateUpdateRequest,
    user: AuthUser = Depends(get_current_user),
) -> AppTemplateUpdatePreview:
    """Everything an update would change, and every conflict to resolve. Writes nothing."""
    with get_session() as session:
        verify_project_capability(session, project_id, user, "app.write")
        install, app_id = _install(session, project_id, install_id, lock=False)
        verify_asset_capability(
            session,
            project_id=project_id,
            asset_kind=AssetKind.APP_WORKSPACE,
            asset_id=app_id,
            user=user,
            required_capability="app.write",
            detail=_APP_GONE,
        )
        verify_project_export_controls(
            session, project_id, user, operation=ProjectPolicyOperation.ASSET_READ_CONTENT
        )
        require_main("update an app from its template")
        plan = _plan(session, install, target_project(session, project_id), body)
        return AppTemplateUpdatePreview.model_validate({**plan.preview, "digest": plan.digest})


def _require_update_authority(
    authz: ProjectAuthz, plan: UpdatePlan, body: AppTemplateUpdateApply
) -> None:
    needed = {
        CREATE_AUTHORITY["entity_types" if patch.kind == "entity type" else "relationship_types"][0]
        for patch in plan.type_patches
    }
    if any(takes_template(change, body.definitions) for change in plan.definitions):
        needed.add(CREATE_AUTHORITY["operation_types"][0])
    for capability in sorted(needed):
        if not authz.can(capability):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"{_UPDATE_ACTION} changes your types or actions, which requires the "
                f"{capability} capability in this project.",
            )


@router.post(
    "/projects/{project_id}/app-template-installs/{install_id}/update",
    response_model=AppTemplateUpdateResult,
)
def apply_app_template_update(
    project_id: uuid.UUID,
    install_id: uuid.UUID,
    body: AppTemplateUpdateApply,
    user: AuthUser = Depends(get_current_user),
) -> AppTemplateUpdateResult:
    """Apply the previewed update with an answer for every conflict, in one transaction."""
    with get_session() as session:
        verify_project_capability(session, project_id, user, "app.write")
        install, app_id = _install(session, project_id, install_id, lock=True)
        authz = verify_asset_capability(
            session,
            project_id=project_id,
            asset_kind=AssetKind.APP_WORKSPACE,
            asset_id=app_id,
            user=user,
            required_capability="app.write",
            detail=_APP_GONE,
        )
        verify_project_irb_active(
            session, project_id, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
        verify_project_export_controls(
            session, project_id, user, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
        require_main("update an app from its template")
        project = target_project(session, project_id)
        plan = _plan(session, install, project, body)
        require_create_authority(
            authz,
            user,
            project,
            [key for key in plan.creates.created_counts() if key != "apps"],
            action=_UPDATE_ACTION,
        )
        _require_update_authority(authz, plan, body)
        try:
            report = execute_update(
                session,
                plan,
                UpdateResolutions(
                    files={
                        path: FileResolution(None if answer.delete else answer.content)
                        for path, answer in body.files.items()
                    },
                    dependencies=dict(body.dependencies),
                    definitions=dict(body.definitions),
                ),
                digest=body.digest,
                actor_id=parse_actor(user),
            )
        except (AppTemplateError, AppTemplateNotFound) as exc:
            session.rollback()
            refuse(exc)
        result = AppTemplateUpdateResult.model_validate(report)
        session.commit()
        return result
