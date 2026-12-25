"""Project management API."""

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
    visible_project_ids,
)
from backend.api.projects.deletions import router as deletions_router
from backend.core.auth.base import AuthUser
from backend.core.authz.resolver import resolve_project_authz
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.operations.project_deletions import ProjectDeletionRead
from backend.models.projects.projects import Project, ProjectCreate, ProjectRead
from backend.modules.billing.plan_limits import limit_refusal
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.tenants.limits import (
    TenantContextRequiredError,
    TenantLimitExceededError,
    ensure_tenant_project_capacity,
    resolve_project_create_tenant_id,
)

router = APIRouter(prefix="/projects", tags=["projects"])
router.include_router(deletions_router)
logger = logging.getLogger(__name__)


class ProjectEntitlements(BaseModel):
    """The backend-resolved authority the product UI must render."""

    project_id: uuid.UUID
    capabilities: list[str]
    role_keys: list[str]
    source: str


@router.get("", response_model=list[ProjectRead])
def list_projects(
    user: AuthUser = Depends(get_current_user),
) -> list[ProjectRead]:
    with get_session() as session:
        # Show every project the caller has at least viewer access to —
        # owned, direct member, or group member. Empty set short-circuits
        # before the SELECT so an outsider's request doesn't run a
        # redundant ``WHERE id IN ()`` query.
        project_ids = visible_project_ids(session, user)
        if not project_ids:
            return []
        stmt = select(Project).where(col(Project.id).in_(project_ids))
        projects = list(session.scalars(stmt))
        result = []
        for project in projects:
            authz = resolve_project_authz(session, project.id, user)
            if authz is None:
                continue
            result.append(
                ProjectRead.model_validate(project).model_copy(
                    update={
                        "role": authz.public_label,
                        "effective_capabilities": sorted(authz.capabilities),
                    }
                )
            )
        return result


@router.get("/{project_id}/entitlements", response_model=ProjectEntitlements)
def read_project_entitlements(
    project_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> ProjectEntitlements:
    with get_session() as session:
        authz = verify_project_capability(
            session,
            project_id,
            user,
            "project.read",
            detail="Project not found",
        )
        return ProjectEntitlements(
            project_id=project_id,
            capabilities=sorted(authz.capabilities),
            role_keys=list(authz.role_keys),
            source=authz.source,
        )


@router.post("", response_model=ProjectRead, status_code=status.HTTP_201_CREATED)
def create_project(
    body: ProjectCreate,
    user: AuthUser = Depends(require_tenant_capability("tenant.settings.write")),
) -> ProjectRead:
    with get_session() as session:
        actor_id = parse_actor(user)

        # Owning tenant: ambient context, else single-tenant inference
        # (see resolve_project_create_tenant_id for the full precedence).
        try:
            tenant_id = resolve_project_create_tenant_id(session, get_tenant_id())
            ensure_tenant_project_capacity(session, tenant_id)
        except TenantContextRequiredError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc
        except TenantLimitExceededError as exc:
            raise limit_refusal(session, tenant_id, exc) from exc

        project = Project(
            name=body.name.strip()[:512],
            description=body.description,
            owner_id=actor_id,
            tenant_id=tenant_id,
        )
        session.add(project)
        session.flush()
        publish_and_persist(
            session,
            build_domain_event(
                verb="project.created",
                actor_id=actor_id,
                project_id=project.id,
                payload={"name": project.name},
            ),
        )
        session.commit()
        session.refresh(project)
        logger.info("Created project %s", project.id)
        authz = resolve_project_authz(session, project.id, user)
        return ProjectRead.model_validate(project).model_copy(
            update={
                "role": "admin",
                "effective_capabilities": sorted(authz.capabilities) if authz else [],
            }
        )


@router.put("/{project_id}", response_model=ProjectRead)
def update_project(
    project_id: uuid.UUID,
    body: ProjectCreate,
    user: AuthUser = Depends(get_current_user),
) -> ProjectRead:
    with get_session() as session:
        # Project-admin (or system admin via the admin shortcut) can
        # rename. Replaces the prior ``require_admin`` system-admin
        # gate that locked legitimate project_admin members out of
        # their own project's settings.
        verify_project_capability(
            session,
            project_id,
            user,
            "project.settings.write",
            detail="Project not found",
        )
        verify_project_irb_active(
            session,
            project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            project_id,
            user=user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        # The capability gate already raised 404 if the project is missing or
        # the caller lacks it, so this load is guaranteed to return a row
        # (identity-map hit, no extra round trip).
        project = session.get(Project, project_id)
        assert project is not None
        # Snapshot the pre-update name to include in the audit event so
        # consumers can render "renamed from X to Y". Identity-map
        # gotcha: setting project.name after reading it would overwrite
        # the snapshot; capture as a plain string first.
        old_name = project.name
        new_name = body.name.strip()[:512]
        project.name = new_name
        project.description = body.description
        session.add(project)
        if old_name != new_name:
            publish_and_persist(
                session,
                build_domain_event(
                    verb="project.renamed",
                    actor_id=parse_actor(user),
                    project_id=project.id,
                    payload={"old_name": old_name, "new_name": new_name},
                ),
            )
        session.commit()
        session.refresh(project)
        authz = resolve_project_authz(session, project.id, user)
        return ProjectRead.model_validate(project).model_copy(
            update={
                "role": authz.public_label if authz else None,
                "effective_capabilities": sorted(authz.capabilities) if authz else [],
            }
        )


@router.delete("/{project_id}", response_model=ProjectDeletionRead, status_code=202)
def delete_project(
    project_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> ProjectDeletionRead:
    from backend.api.projects.deletions import enqueue_deletion

    return enqueue_deletion(project_id, user)
