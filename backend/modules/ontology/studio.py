"""Project identity and private view preferences for Ontology Studio.

Legacy workspace rows remain private preference/evidence records. They never
create an ontology boundary: ontology definitions follow project and branch.
"""

from __future__ import annotations

import uuid

from fastapi import HTTPException
from sqlmodel import col, select

from backend.core.auth.actors import parse_actor
from backend.core.auth.asset_capability import verify_asset_capability, verify_project_capability
from backend.core.ontology.branch_scope import (
    current_project_branch_id,
    exact_branch_scope_clause,
    visible_scoped_row_or_none,
)
from backend.core.ops.audit_log import record_event
from backend.models.projects.projects import Project
from backend.models.workspaces.ontology import OntologyWorkspace
from backend.models.workspaces.ontology_studio_views import OntologyStudioView
from backend.modules.assets.types import AssetKind


def resolve_studio_project(session, identifier: uuid.UUID, user, capability="ontology.schema.read"):
    if user is None:
        raise HTTPException(404, "The Data Map was not found")
    project = session.get(Project, identifier)
    if project is None:
        legacy = visible_scoped_row_or_none(session, OntologyWorkspace, identifier)
        if legacy is None:
            raise HTTPException(404, "The Data Map was not found")
        verify_asset_capability(
            session,
            project_id=legacy.project_id,
            asset_kind=AssetKind.ONTOLOGY_WORKSPACE,
            asset_id=legacy.id,
            user=user,
            required_capability=capability,
            detail="The Data Map was not found",
        )
        project = session.get(Project, legacy.project_id)
    if project is None:
        raise HTTPException(404, "The Data Map was not found")
    verify_project_capability(session, project.id, user, capability)
    branch_id = current_project_branch_id()
    if branch_id is not None:
        from backend.modules.project_branches.service import active_branch

        if active_branch(session, project=project, branch_id=branch_id) is None:
            raise HTTPException(404, "The Data Map was not found")
    return project


def private_view(session, project_id: uuid.UUID, user):
    """Only the actor's view, with read-only fallback to their legacy settings."""
    if (
        user is None
        or user.principal_kind != "user"
        or user.api_key_id is not None
        or user.public_app_viewer
    ):
        return None
    actor = parse_actor(user)
    branch = current_project_branch_id()
    view = session.exec(
        select(OntologyStudioView).where(
            OntologyStudioView.project_id == project_id,
            OntologyStudioView.user_id == actor,
            col(OntologyStudioView.branch_id).is_(None)
            if branch is None
            else OntologyStudioView.branch_id == branch,
        )
    ).first()
    if view is not None:
        return view
    return session.exec(
        select(OntologyWorkspace)
        .where(
            OntologyWorkspace.project_id == project_id,
            OntologyWorkspace.created_by == actor,
            exact_branch_scope_clause(OntologyWorkspace),
        )
        .order_by(col(OntologyWorkspace.updated_at).desc(), col(OntologyWorkspace.id))
    ).first()


def studio_view(session, identifier: uuid.UUID, user, capability="ontology.workspace.read"):
    project = resolve_studio_project(session, identifier, user, capability)
    view = private_view(session, project.id, user)
    # Detached response/context only. The project is the durable tool identity;
    # no new asset or folder placement is created when the Studio opens.
    return OntologyWorkspace(
        id=project.id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        project_branch_id=current_project_branch_id(),
        name="Data Map",
        settings_json=dict(view.settings_json) if view else {},
        created_at=project.created_at,
        updated_at=view.updated_at if view else project.updated_at,
    )


def save_private_view(session, project_id: uuid.UUID, user, settings: dict):
    from backend.api.workspaces.settings_guard import require_valid_settings_json

    if (
        user is None
        or user.principal_kind != "user"
        or user.api_key_id is not None
        or user.public_app_viewer
    ):
        raise HTTPException(422, "View preferences require a personal session")
    require_valid_settings_json(settings)
    project = resolve_studio_project(session, project_id, user, "ontology.workspace.read")
    # Serialize first-use preference creation under the existing project lock.
    session.exec(select(Project).where(Project.id == project.id).with_for_update()).one()
    actor = parse_actor(user)
    branch = current_project_branch_id()
    row = session.exec(
        select(OntologyStudioView).where(
            OntologyStudioView.project_id == project.id,
            OntologyStudioView.user_id == actor,
            col(OntologyStudioView.branch_id).is_(None)
            if branch is None
            else OntologyStudioView.branch_id == branch,
        )
    ).first()
    if row is None:
        row = OntologyStudioView(
            project_id=project.id,
            tenant_id=project.tenant_id,
            branch_id=branch,
            user_id=actor,
        )
    row.settings_json = settings
    session.add(row)
    record_event(
        session=session,
        event_type="ontology_studio.view_saved",
        actor=user,
        target_type="project",
        target_id=str(project.id),
        details={
            "project_id": str(project.id),
            "view_id": str(row.id),
            "branch_id": str(branch) if branch else None,
        },
    )
    session.flush()
    return studio_view(session, project.id, user)
