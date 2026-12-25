"""Shared refusals and authority checks of the app template routes."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import NoReturn

from fastapi import HTTPException, status
from sqlmodel import Session

from backend.api.auth.tenant_capabilities import has_tenant_capability
from backend.core.auth.base import AuthUser
from backend.core.authz.resolver import ProjectAuthz
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.projects.projects import Project
from backend.modules.app_templates import (
    AppTemplateConflict,
    AppTemplateError,
    AppTemplateForbidden,
    AppTemplateNotFound,
)

#: Report key -> (project capability, tenant capability or None) to create that kind.
CREATE_AUTHORITY: dict[str, tuple[str, str | None]] = {
    "entity_types": ("ontology.schema.write", None),
    "relationship_types": ("ontology.relationship_type.write", None),
    "functions": ("pipeline.read", "tenant.ontology.manage"),
    "agent_tasks": ("pipeline.read", "tenant.pipeline.manage"),
    "connectors": ("asset.write.content", None),
    "pipelines": ("pipeline.read", "tenant.pipeline.manage"),
    "operation_types": ("operation.type.write", None),
    "rules": ("operation.rule.write", None),
    "apps": ("app.write", None),
}


def refuse(exc: AppTemplateError | AppTemplateNotFound) -> NoReturn:
    if isinstance(exc, AppTemplateNotFound):
        code = status.HTTP_404_NOT_FOUND
    elif isinstance(exc, AppTemplateForbidden):
        code = status.HTTP_403_FORBIDDEN
    elif isinstance(exc, AppTemplateConflict):
        code = status.HTTP_409_CONFLICT
    else:
        code = status.HTTP_400_BAD_REQUEST
    raise HTTPException(status_code=code, detail=str(exc)) from exc


def require_main(action: str) -> None:
    if current_project_branch_id() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Select Main to {action}. App templates are published from and "
            "installed into Main.",
        )


def target_project(session: Session, project_id: uuid.UUID) -> Project:
    project = session.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return project


def require_create_authority(
    authz: ProjectAuthz, user: AuthUser, project: Project, keys: Iterable[str], *, action: str
) -> None:
    """Refuse unless the caller may create every kind ``keys`` names (report keys)."""
    for key in keys:
        project_capability, tenant_capability = CREATE_AUTHORITY[key]
        if not authz.can(project_capability):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"{action} creates {key.replace('_', ' ')}, which "
                f"requires the {project_capability} capability in this project.",
            )
        if tenant_capability is not None and not has_tenant_capability(
            user, tenant_capability, tenant_id=project.tenant_id
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"{action} creates {key.replace('_', ' ')}, which "
                f"requires the {tenant_capability} capability.",
            )
