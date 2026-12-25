import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import func, text
from sqlmodel import Session, col, select

from backend.api.auth import is_system_admin_request, require_system_admin
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session, parse_actor
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.runtime import reserve_dispatch
from backend.models.access.users import User
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.models.projects.tenant_reassignment_runs import (
    TENANT_REASSIGNMENT_STATUSES,
    ProjectTenantReassignmentRunRead,
)
from backend.modules.ontology.active_revision_access import active_entity_graph_revision_ids
from backend.modules.projects.tenant_reassignment import ProjectReassignmentError
from backend.modules.projects.tenant_reassignment_run_kind import (
    TENANT_REASSIGNMENT_RUN_KIND,
)
from backend.modules.projects.tenant_reassignment_runs import (
    enqueue_tenant_reassignment_run,
    latest_tenant_reassignment_run,
    request_tenant_reassignment_cancellation,
)
from backend.workers.project_tenant_reassignment import (
    enqueue_project_tenant_reassignment_run,
)

router = APIRouter()


class AdminProjectRead(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    owner_id: uuid.UUID
    owner_display_name: str | None = None
    owner_email: str | None = None
    tenant_id: uuid.UUID | None = None
    created_at: datetime
    updated_at: datetime
    member_count: int
    active_asset_count: int
    archived_asset_count: int
    last_activity_at: datetime | None = None
    irb_metadata: dict | None = None
    export_controls: dict | None = None
    ferpa_protected: bool = False
    active_entity_graph_revision_id: uuid.UUID | None = None
    # What the caller may do with this project, from the same resolver the
    # project routes gate on. Listing needs only tenant.settings.read, so a grant
    # holder can see projects they cannot open or change.
    can_open: bool = False
    can_view_members: bool = False
    can_edit: bool = False
    can_delete: bool = False


@dataclass(frozen=True)
class _ProjectInventory:
    owners: dict[uuid.UUID, User]
    member_counts: dict[uuid.UUID, int]
    active_asset_counts: dict[uuid.UUID, int]
    archived_asset_counts: dict[uuid.UUID, int]
    last_activity_at: dict[uuid.UUID, datetime]
    active_revision_ids: dict[uuid.UUID, uuid.UUID]


def _project_asset_counts(
    session: Session,
    project_ids: tuple[uuid.UUID, ...],
) -> tuple[dict[uuid.UUID, int], dict[uuid.UUID, int]]:
    """Active and archived assets per project, from the database's aggregate function.

    The function checks ``tenant.settings.read`` itself and returns counts only, so
    the grid does not depend on the caller reading each project.
    """
    wanted = set(project_ids)
    active: dict[uuid.UUID, int] = {}
    archived: dict[uuid.UUID, int] = {}
    for row in session.execute(
        text("SELECT * FROM public.lodge_admin_project_asset_counts()")
    ).all():
        if row.project_id in wanted:
            active[row.project_id] = int(row.active_count)
            archived[row.project_id] = int(row.archived_count)
    return active, archived


def _load_project_inventory(session: Session, projects: Sequence[Project]) -> _ProjectInventory:
    project_ids = tuple(project.id for project in projects)
    owner_ids = tuple({project.owner_id for project in projects})
    owners = {
        owner.id: owner
        for owner in session.exec(select(User).where(col(User.id).in_(owner_ids))).all()
    }
    active_assets, archived_assets = _project_asset_counts(session, project_ids)
    member_project_id = col(ProjectMember.project_id)
    member_counts = {
        project_id: int(count)
        for project_id, count in session.exec(
            select(member_project_id, func.count())
            .where(member_project_id.in_(project_ids))
            .group_by(member_project_id)
        ).all()
    }
    event_project_id = col(DomainEvent.project_id)
    last_activity_at = {
        project_id: emitted_at
        for project_id, emitted_at in session.exec(
            select(event_project_id, func.max(DomainEvent.emitted_at))
            .where(event_project_id.in_(project_ids))
            .group_by(event_project_id)
        ).all()
        if project_id is not None and emitted_at is not None
    }
    active_revision_ids = active_entity_graph_revision_ids(
        session,
        project_ids=project_ids,
    )
    return _ProjectInventory(
        owners=owners,
        member_counts=member_counts,
        active_asset_counts=active_assets,
        archived_asset_counts=archived_assets,
        last_activity_at=last_activity_at,
        active_revision_ids=active_revision_ids,
    )


def _owners_only(session: Session, projects: Sequence[Project]) -> _ProjectInventory:
    """The summary inventory: owners for display, every count left at zero.

    The full inventory unions counts across every gallery asset table
    (entities included) and reads the event log; the project picker and
    every other name-only caller must not pay for that on each page load.
    """

    owner_ids = tuple({project.owner_id for project in projects})
    owners = {
        owner.id: owner
        for owner in session.exec(select(User).where(col(User.id).in_(owner_ids))).all()
    }
    return _ProjectInventory(
        owners=owners,
        member_counts={},
        active_asset_counts={},
        archived_asset_counts={},
        last_activity_at={},
        active_revision_ids={},
    )


def _to_admin_project_read(
    session: Session,
    project: Project,
    inventory: _ProjectInventory,
    caller: AuthUser,
) -> AdminProjectRead:
    from backend.core.authz.resolver import resolve_project_authz

    owner = inventory.owners.get(project.owner_id)
    authz = resolve_project_authz(session, project.id, caller)

    def can(capability: str) -> bool:
        return authz is not None and authz.can(capability)

    return AdminProjectRead(
        id=project.id,
        name=project.name,
        description=project.description,
        owner_id=project.owner_id,
        owner_display_name=owner.display_name if owner else None,
        owner_email=owner.email if owner else None,
        tenant_id=project.tenant_id,
        created_at=project.created_at,
        updated_at=project.updated_at,
        member_count=inventory.member_counts.get(project.id, 0),
        active_asset_count=inventory.active_asset_counts.get(project.id, 0),
        archived_asset_count=inventory.archived_asset_counts.get(project.id, 0),
        last_activity_at=inventory.last_activity_at.get(project.id),
        irb_metadata=project.irb_metadata,
        export_controls=project.export_controls,
        ferpa_protected=project.ferpa_protected,
        active_entity_graph_revision_id=inventory.active_revision_ids.get(project.id),
        can_open=can("project.read"),
        can_view_members=can("project.member.read"),
        can_edit=can("project.settings.write"),
        can_delete=can("project.delete"),
    )


@router.get("/projects", response_model=list[AdminProjectRead])
def list_all_projects(
    view: Literal["summary", "full"] = Query(default="summary"),
    admin: AuthUser = Depends(require_tenant_capability("tenant.settings.read")),
) -> list[AdminProjectRead]:
    """List projects visible to the calling admin.

    The default summary view carries identity and owner; member, asset and
    activity counts are zero or null. Only the admin projects grid renders
    those, and it asks for ``view=full``.

    Tenant self-service, not operator-only: the admin console cannot render
    any project-scoped page without this list, so a tenant admin must reach
    it - scoped to their own tenant. A system admin (admin with no tenant,
    the require_system_admin definition) sees every project.

    Fail-closed: the cross-tenant listing is granted only on the explicit
    system-admin check, never on a merely-absent ambient scope, so a future
    NULL-tenant-but-not-operator principal (the SSO/SCIM provisioning gap)
    cannot silently receive every tenant's projects.
    """
    is_system_admin = is_system_admin_request(admin)
    scoped_tenant_id = admin.tenant_id if admin.tenant_id is not None else get_tenant_id()
    if not is_system_admin and scoped_tenant_id is None:
        return []
    with get_session() as session:
        stmt = select(Project).order_by(col(Project.updated_at).desc())
        if not is_system_admin:
            stmt = stmt.where(col(Project.tenant_id) == scoped_tenant_id)
        projects = session.exec(stmt).all()
        if not projects:
            return []
        inventory = (
            _load_project_inventory(session, projects)
            if view == "full"
            else _owners_only(session, projects)
        )
        return [_to_admin_project_read(session, project, inventory, admin) for project in projects]


class ReassignTenantBody(BaseModel):
    tenant_id: uuid.UUID


@router.put(
    "/projects/{project_id}/tenant",
    response_model=ProjectTenantReassignmentRunRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def reassign_project_to_tenant(
    project_id: uuid.UUID,
    body: ReassignTenantBody,
    admin: AuthUser = Depends(require_system_admin),
) -> ProjectTenantReassignmentRunRead:
    """Queue a move of a project (and all its data) to a different tenant.

    System-admin only -- this is a cross-tenant operation. The move re-stamps
    ``tenant_id`` across every row belonging to the project, which is bounded by
    the size of the schema rather than the size of the project, so it runs in a
    worker: this returns the run to watch, not the finished move.

    A project already being moved returns its live run rather than queueing a
    second one, because two moves of one project only serialize on each other's
    row locks.
    """
    with get_session() as session:
        try:
            run, created = enqueue_tenant_reassignment_run(
                session,
                project_id=project_id,
                target_tenant_id=body.tenant_id,
                actor_id=parse_actor(admin),
            )
        except ProjectReassignmentError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        run_id = run.id
        # A run this call created already holds its broker offer. An existing
        # one is re-offered only when its offer expired, so a retry cannot pile
        # duplicate messages onto a move that is already queued.
        dispatchable = created or (
            run.status in TENANT_REASSIGNMENT_STATUSES.queued
            and reserve_dispatch(session, TENANT_REASSIGNMENT_RUN_KIND, run.id)
        )
        session.commit()
        session.refresh(run)
        result = ProjectTenantReassignmentRunRead.model_validate(run)
    if dispatchable:
        # After the commit: a worker that claims a row nobody has committed yet
        # refuses the claim and the move sits queued until recovery notices.
        enqueue_project_tenant_reassignment_run(str(run_id))
    return result


@router.get(
    "/projects/{project_id}/tenant-move",
    response_model=Optional[ProjectTenantReassignmentRunRead],
)
def get_project_tenant_move(
    project_id: uuid.UUID,
    _admin: AuthUser = Depends(require_system_admin),
) -> Optional[ProjectTenantReassignmentRunRead]:
    """The live move for this project, or the last one that ran."""

    with get_session() as session:
        run = latest_tenant_reassignment_run(session, project_id=project_id)
        if run is None:
            return None
        return ProjectTenantReassignmentRunRead.model_validate(run)


@router.post(
    "/projects/{project_id}/tenant-move/cancel",
    response_model=ProjectTenantReassignmentRunRead,
)
def cancel_project_tenant_move(
    project_id: uuid.UUID,
    admin: AuthUser = Depends(require_system_admin),
) -> ProjectTenantReassignmentRunRead:
    """Ask the live move to stop. It rolls back, so nothing lands half-moved."""

    with get_session() as session:
        run = latest_tenant_reassignment_run(session, project_id=project_id)
        if run is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No move to cancel")
        request_tenant_reassignment_cancellation(session, run=run, actor_id=parse_actor(admin))
        session.commit()
        session.refresh(run)
        return ProjectTenantReassignmentRunRead.model_validate(run)


__all__ = ["AdminProjectRead", "router"]
