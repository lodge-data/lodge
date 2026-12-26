"""Build a saved app revision for a later, separately authorized publication."""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import dramatiq
from dramatiq.middleware import Shutdown, TimeLimitExceeded
from sqlalchemy import or_
from sqlmodel import col, select

from backend.core.auth.asset_capability import verify_asset_capability
from backend.core.auth.base import AuthUser
from backend.core.auth.system_admin import is_system_admin_user
from backend.core.connectors.security.crypto import encrypt_string
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.branch_visibility import is_main_owned, main_owned_clause
from backend.models.access.users import User
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.workspaces.app import AppWorkspace
from backend.modules.app_workspaces.compiler import JOB_TYPE, AppBuildCancelled, compile_saved_app
from backend.modules.assets import AssetKind
from backend.workers import runtime

logger = logging.getLogger(__name__)


def _cancelled(job_id: uuid.UUID) -> bool:
    with runtime.get_session() as session:
        job = session.get(IngestionJob, job_id)
        return job is None or job.status != "running"


def _finish(
    job_id: uuid.UUID, *, status: str, details: dict[str, Any], error: str | None = None
) -> None:
    with runtime.get_session() as session:
        job = session.exec(
            select(IngestionJob).where(IngestionJob.id == job_id).with_for_update()
        ).first()
        if job is None or job.status not in {"pending", "running"}:
            return
        job.status = status
        job.completed_at = datetime.now(timezone.utc)
        job.error_message = error
        job.result_details = {**(job.result_details or {}), **details}
        session.add(job)
        session.commit()


#: Its own queue, so a person waiting to publish never waits behind a connector
#: sync. A worker process runs one message per queue at a time
#: (``WORKER_QUEUE_PREFETCH``), and one sync can hold ``connectors`` for hours.
#: Served by the always-on compose branch-worker (``VM_BRANCH_WORKER_QUEUES``).
@dramatiq.actor(queue_name="app_builds", max_retries=0, time_limit=240_000, notify_shutdown=True)
def build_public_app(job_id: str) -> None:
    # Publication builds are exclusively Main work even if a recovery dispatch
    # inherited a branch context from its caller.
    with selected_branch_scope(None):
        _build_public_app(job_id)


def _build_public_app(job_id: str) -> None:
    jid = uuid.UUID(job_id)
    try:
        with runtime.get_session() as session:
            job = session.exec(
                select(IngestionJob).where(IngestionJob.id == jid).with_for_update()
            ).first()
            if (
                job is None
                or job.job_type != JOB_TYPE
                or job.status != "pending"
                or not is_main_owned(job, session)
            ):
                return
            details = dict(job.result_details or {})
            actor = session.get(User, job.started_by)
            if actor is None or not actor.is_active:
                raise PermissionError("The publisher is no longer active.")
            user = AuthUser(
                user_id=str(actor.id),
                email=actor.email,
                display_name=actor.display_name,
                is_admin=actor.is_admin,
                tenant_id=actor.tenant_id,
            )
            tenant_id, project_id = job.tenant_id, job.project_id
            job.status = "running"
            job.started_at = datetime.now(timezone.utc)
            job.result_details = {
                **details,
                "phase": "building",
                "phase_label": "Building saved app",
            }
            session.add(job)
            session.commit()

        with (
            tenant_scope(tenant_id),
            principal_scope(
                AccessPrincipal("user", user.user_id, system_admin=is_system_admin_user(user))
            ),
        ):
            with runtime.get_session() as session:
                workspace_id = uuid.UUID(details["workspace_id"])
                workspace = session.get(AppWorkspace, workspace_id)
                if (
                    workspace is None
                    or workspace.project_id != project_id
                    or workspace.archived_at is not None
                    or not is_main_owned(workspace, session)
                ):
                    raise PermissionError("The app is no longer available.")
                verify_asset_capability(
                    session,
                    project_id=project_id,
                    asset_kind=AssetKind.APP_WORKSPACE,
                    asset_id=workspace_id,
                    user=user,
                    required_capability="app.read",
                )
                if workspace.revision != details["revision"]:
                    raise ValueError("The app changed before the build started. Start a new build.")
                source_files, dependencies = (
                    dict(workspace.source_files),
                    dict(workspace.dependencies),
                )
            result = compile_saved_app(
                source_files, dependencies, cancelled=lambda: _cancelled(jid)
            )
            _finish(
                jid,
                status="complete",
                details={
                    "phase": "ready",
                    "phase_label": "Ready to publish",
                    "encrypted_output": encrypt_string(
                        json.dumps(result, ensure_ascii=False, separators=(",", ":"))
                    ),
                    "encrypted_warnings": encrypt_string(
                        json.dumps(result["warnings"], ensure_ascii=False)
                    ),
                },
            )
    except AppBuildCancelled:
        return
    except (Shutdown, TimeLimitExceeded):
        _finish(
            jid,
            status="failed",
            details={"phase": "failed", "phase_label": "Build interrupted"},
            error="The build worker stopped. Start a new build.",
        )
        raise
    except Exception as exc:
        logger.error("App build failed for job %s", jid)
        _finish(
            jid,
            status="failed",
            details={
                "phase": "failed",
                "phase_label": "Build failed",
                "encrypted_error": encrypt_string(str(exc)),
            },
            error="The app build failed. See build details.",
        )


def recover_app_builds(session: Any) -> int:
    """Redeliver missed queued jobs, fail dead workers, and expire old bundles."""
    with selected_branch_scope(None):
        return _recover_app_builds(session)


def _recover_app_builds(session: Any) -> int:
    now = datetime.now(timezone.utc)
    rows = session.exec(
        select(IngestionJob)
        .where(
            IngestionJob.job_type == JOB_TYPE,
            main_owned_clause(IngestionJob),
            or_(
                (col(IngestionJob.status) == "pending")
                & (col(IngestionJob.updated_at) < now - timedelta(minutes=2)),
                (col(IngestionJob.status) == "running")
                & (col(IngestionJob.started_at) < now - timedelta(minutes=10)),
                (col(IngestionJob.status) == "complete")
                & (col(IngestionJob.completed_at) < now - timedelta(days=7)),
            ),
        )
        .order_by(col(IngestionJob.updated_at))
        .limit(25)
        .with_for_update(skip_locked=True)
    ).all()
    recovered = 0
    for job in rows:
        details = dict(job.result_details or {})
        if job.status == "pending":
            try:
                build_public_app.send_with_options(
                    args=(str(job.id),), tenant_id=str(job.tenant_id) if job.tenant_id else None
                )
            except Exception:
                logger.exception("Could not redeliver app build %s", job.id)
                continue
            details["phase_label"] = "Waiting to build"
            job.updated_at = now
        elif job.status == "running":
            job.status = "failed"
            job.completed_at = now
            job.error_message = "The build worker stopped. Start a new build."
            details.update(phase="failed", phase_label="Build worker stopped")
        else:
            details.pop("encrypted_output", None)
            job.status = "expired"
            details.update(phase="expired", phase_label="Build expired; start a new build")
        job.result_details = details
        session.add(job)
        recovered += 1
    session.commit()
    return recovered
