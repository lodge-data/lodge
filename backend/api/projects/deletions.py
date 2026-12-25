"""Enqueue, inspect and cancel project deletion without occupying the API loop."""

import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlmodel import col, select

from backend.api.admin_entity.type_dependents import links_conflict
from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.models.base import utcnow
from backend.models.operations.project_deletions import (
    TERMINAL,
    ProjectDeletion,
    ProjectDeletionRead,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.foreign_inbound import ForeignLinksError, require_no_inbound_links
from backend.modules.projects.deletion_run_kind import DELETION_RUN_KIND

router = APIRouter()


def authorize_deletion(session, project_id: uuid.UUID, user: AuthUser) -> None:
    from backend.core.ontology.branch_scope import BranchScopeViolation
    from backend.core.project_branches.namespace import assert_main_branch_external_mutation

    try:
        assert_main_branch_external_mutation("project deletion")
    except BranchScopeViolation as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    verify_project_capability(
        session, project_id, user, "project.delete", detail="Project not found"
    )
    project = session.get(Project, project_id)
    if project is not None:
        try:
            require_no_inbound_links(session, project, action="deleted")
        except ForeignLinksError as exc:
            raise links_conflict(exc) from exc
    verify_project_irb_active(
        session, project_id, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
    )
    verify_project_export_controls(
        session, project_id, user=user, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
    )


def enqueue_deletion(project_id: uuid.UUID, user: AuthUser) -> ProjectDeletionRead:
    with get_session() as session:
        authorize_deletion(session, project_id, user)
        # Serialize competing requests for this project, including the first insert.
        locked = session.execute(
            text("SELECT pg_try_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"project-delete:{project_id}"},
        ).scalar_one()
        if not locked:
            raise HTTPException(409, "A deletion request is being queued. Try again shortly.")
        active = session.scalars(
            select(ProjectDeletion).where(
                ProjectDeletion.target_project_id == project_id,
                col(ProjectDeletion.status).in_(list(DELETION_RUN_KIND.statuses.active)),
            )
        ).first()
        if active is not None:
            return ProjectDeletionRead.model_validate(active)
        project = session.get(Project, project_id)
        assert project is not None
        row = ProjectDeletion(
            target_project_id=project_id,
            project_name=project.name,
            tenant_id=project.tenant_id,
            requested_by=parse_actor(user),
            principal=user.model_dump(mode="json"),
            deadline_at=DELETION_RUN_KIND.deadline_from(utcnow()),
            last_dispatched_at=utcnow(),
            dispatch_expires_at=utcnow() + DELETION_RUN_KIND.dispatch_ttl,
            dispatch_count=1,
        )
        session.add(row)
        session.flush()
        record_event(
            session=session,
            event_type="project.deletion.queued",
            actor=user,
            target_type="project",
            target_id=str(project_id),
            details={"deletion_id": str(row.id)},
            required=True,
        )
        session.commit()
        session.refresh(row)
        response = ProjectDeletionRead.model_validate(row)
    dispatch_deletion(response.id)
    return response


def dispatch_deletion(job_id: uuid.UUID) -> None:
    try:
        from backend.workers.operations.project_deletions import run_project_deletion

        run_project_deletion.send(str(job_id))
    except Exception as exc:
        with get_session() as session:
            row = session.get(ProjectDeletion, job_id)
            assert row is not None
            row.status = "failed"
            row.phase = "Could not start deletion"
            row.error_text = "The deletion worker could not be reached. Please retry."
            row.completed_at = utcnow()
            session.add(row)
            session.commit()
        raise HTTPException(503, "The deletion worker could not be reached. Please retry.") from exc


def visible_deletion(session, job_id: uuid.UUID, user: AuthUser) -> ProjectDeletion:
    row = session.get(ProjectDeletion, job_id)
    if row is None or (user.tenant_id is not None and row.tenant_id not in (None, user.tenant_id)):
        raise HTTPException(404, "Deletion not found")
    if (
        user.granted_project_ids is not None
        and row.target_project_id not in user.granted_project_ids
    ):
        raise HTTPException(404, "Deletion not found")
    if session.get(Project, row.target_project_id) is not None:
        verify_project_capability(
            session, row.target_project_id, user, "project.delete", detail="Deletion not found"
        )
    elif row.requested_by != parse_actor(user) and not user.is_admin:
        raise HTTPException(404, "Deletion not found")
    return row


@router.get("/deletions/{job_id}", response_model=ProjectDeletionRead)
def get_project_deletion(
    job_id: uuid.UUID, user: AuthUser = Depends(get_current_user)
) -> ProjectDeletionRead:
    with get_session() as session:
        return ProjectDeletionRead.model_validate(visible_deletion(session, job_id, user))


@router.post("/deletions/{job_id}/cancel", response_model=ProjectDeletionRead)
def cancel_project_deletion(
    job_id: uuid.UUID, user: AuthUser = Depends(get_current_user)
) -> ProjectDeletionRead:
    with get_session() as session:
        row = visible_deletion(session, job_id, user)
        session.refresh(row, with_for_update=True)
        if row.status in TERMINAL:
            return ProjectDeletionRead.model_validate(row)
        record_event(
            session=session,
            event_type="project.deletion.cancel_requested",
            actor=user,
            target_type="project",
            target_id=str(row.target_project_id),
            details={"deletion_id": str(row.id)},
            required=True,
        )
        row.cancel_requested_at = utcnow()
        row.cancel_requested = True
        row.status = "cancelled" if row.status == "queued" else "cancelling"
        if row.status == "cancelled":
            row.completed_at = utcnow()
            row.phase = "Cancelled"
        session.add(row)
        session.commit()
        # Interrupt this job's tagged statement only. A recycled PID cannot target unrelated work.
        if row.database_pid is not None:
            session.execute(
                text(
                    "SELECT pg_cancel_backend(pid) FROM pg_stat_activity "
                    "WHERE pid=:pid AND application_name=:tag AND state='active'"
                ),
                {"pid": row.database_pid, "tag": f"project-delete:{row.id}"},
            )
            session.commit()
        session.refresh(row)
        return ProjectDeletionRead.model_validate(row)


@router.post("/deletions/{job_id}/retry", response_model=ProjectDeletionRead, status_code=202)
def retry_project_deletion(
    job_id: uuid.UUID, user: AuthUser = Depends(get_current_user)
) -> ProjectDeletionRead:
    from backend.core.ontology.branch_scope import BranchScopeViolation
    from backend.core.project_branches.namespace import assert_main_branch_external_mutation

    try:
        assert_main_branch_external_mutation("project deletion retry")
    except BranchScopeViolation as exc:
        raise HTTPException(409, str(exc)) from exc
    with get_session() as session:
        row = visible_deletion(session, job_id, user)
        session.refresh(row, with_for_update=True)
        if row.status not in {"failed", "cancelled"}:
            raise HTTPException(409, "Only a failed or stopped deletion can be retried")
        if not row.records_deleted:
            authorize_deletion(session, row.target_project_id, user)
        locked = session.execute(
            text("SELECT pg_try_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"project-delete:{row.target_project_id}"},
        ).scalar_one()
        active = session.scalars(
            select(ProjectDeletion).where(
                ProjectDeletion.target_project_id == row.target_project_id,
                col(ProjectDeletion.status).in_(list(DELETION_RUN_KIND.statuses.active)),
            )
        ).first()
        if not locked or active is not None:
            raise HTTPException(409, "Another deletion is already active for this project")
        if row.lease_token is not None:
            raise HTTPException(409, "The previous deletion worker still owns this job")
        row.lease_expires_at = None
        row.failure_kind = None
        row.blocked_reason = None
        row.status, row.phase = "queued", "Waiting for a worker"
        row.attempt_count = 0
        row.deadline_at = DELETION_RUN_KIND.deadline_from(utcnow())
        row.dispatch_expires_at = utcnow() + DELETION_RUN_KIND.dispatch_ttl
        row.last_dispatched_at = utcnow()
        row.dispatch_count += 1
        row.cancel_requested_at = None
        row.cancel_requested, row.error_text, row.completed_at = False, None, None
        row.principal = user.model_dump(mode="json")
        session.add(row)
        record_event(
            session=session,
            event_type="project.deletion.retried",
            actor=user,
            target_type="project",
            target_id=str(row.target_project_id),
            details={"deletion_id": str(row.id)},
            required=True,
        )
        session.commit()
        session.refresh(row)
        response = ProjectDeletionRead.model_validate(row)
    dispatch_deletion(job_id)
    return response
