"""Governed lifecycle for filesystem-backed React app IDE sessions."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlmodel import Session, col, select

from backend.config import settings
from backend.core.ontology.branch_scope import (
    current_project_branch_id,
    exact_branch_scope_clause,
)
from backend.models.workspaces.app import AppWorkspace
from backend.models.workspaces.app_ide import AppIdeSession
from backend.modules.app_workspaces.ide_filesystem import (
    AppIdeFilesystemError,
    AppIdeFlushTimeout,
    dependencies_from_package_json,
    materialize_workspace,
    request_editor_flush,
    runtime_is_ready,
    scan_workspace,
)
from backend.modules.app_workspaces.ide_runtime import (
    MANIFEST_SCHEMA,
    AppIdeRuntimeTimeout,
    AppIdeRuntimeUnavailable,
    AppIdeSessionError,
    AppIdeSessionExpired,
    AppIdeSessionNotFound,
    AppIdeSessionStartError,
    _aware,
    _revoke_manifest_if_present,
    _session_ttl_seconds,
    _stop_row,
    _validate_public_origin,
    _validated_workspace_path,
    _write_manifest,
    publish_session,
)
from backend.modules.app_workspaces.locking import lock_visible_app_workspace
from backend.modules.app_workspaces.service import (
    AppWorkspaceRevisionConflict,
    update_app_workspace,
)


@dataclass(frozen=True)
class AppIdeSessionLaunch:
    row: AppIdeSession
    launch_url: str


def create_ide_session(
    session: Session,
    *,
    workspace: AppWorkspace,
    requested_workspace_id: uuid.UUID,
    actor_id: uuid.UUID,
    parent_origin: str | None,
) -> AppIdeSessionLaunch:
    """Create a fresh session generation and revoke prior active generations.

    ``parent_origin`` is the verified tenant custom domain the editor will be
    framed by, or None for the deployment's configured Lodge parent.
    """

    _validate_public_origin()
    locked_workspace = lock_visible_app_workspace(session, workspace.id)
    if locked_workspace is None or locked_workspace.project_id != workspace.project_id:
        raise AppIdeSessionNotFound("App workspace not found")
    now = datetime.now(timezone.utc)
    ttl_seconds = _session_ttl_seconds()
    active_rows = session.exec(
        select(AppIdeSession)
        .where(AppIdeSession.requested_workspace_id == requested_workspace_id)
        .where(AppIdeSession.created_by == actor_id)
        .where(AppIdeSession.status == "active")
        .where(exact_branch_scope_clause(AppIdeSession))
        .order_by(col(AppIdeSession.created_at).desc())
        .with_for_update()
    ).all()
    row = AppIdeSession(
        tenant_id=locked_workspace.tenant_id,
        project_id=locked_workspace.project_id,
        project_branch_id=current_project_branch_id(),
        requested_workspace_id=requested_workspace_id,
        workspace_id=locked_workspace.id,
        created_by=actor_id,
        workspace_revision=locked_workspace.revision,
        exchange_token_hash="",
        workspace_path="",
        expires_at=now + timedelta(seconds=ttl_seconds),
        renewed_at=now,
        parent_origin=parent_origin,
    )
    launch_url = publish_session(
        session,
        row,
        materialize=lambda: materialize_workspace(
            locked_workspace,
            shared_root=settings.app_ide_shared_root,
            session_id=row.id,
        ),
        previous=list(active_rows),
    )
    return AppIdeSessionLaunch(row=row, launch_url=launch_url)


def save_ide_session(
    session: Session,
    *,
    requested_workspace_id: uuid.UUID,
    session_id: uuid.UUID,
    actor_id: uuid.UUID,
) -> AppWorkspace:
    """Validate the complete runtime tree and save it through the asset gateway."""

    preliminary_row = _session_row(
        session,
        requested_workspace_id=requested_workspace_id,
        session_id=session_id,
        actor_id=actor_id,
        lock=False,
    )
    locked_workspace = lock_visible_app_workspace(session, requested_workspace_id)
    if locked_workspace is None or locked_workspace.project_id != preliminary_row.project_id:
        raise AppIdeSessionNotFound("App workspace not found")
    row = _session_row(
        session,
        requested_workspace_id=requested_workspace_id,
        session_id=session_id,
        actor_id=actor_id,
        lock=True,
    )
    now = datetime.now(timezone.utc)
    if row.status != "active":
        raise AppIdeSessionNotFound("App IDE session not found")
    if _aware(row.expires_at) <= now:
        _stop_row(row, now=now)
        _revoke_manifest_if_present(row)
        session.flush()
        raise AppIdeSessionExpired("App IDE session expired")
    workspace_path = _validated_workspace_path(row)
    try:
        request_editor_flush(
            workspace_path,
            timeout_seconds=settings.app_ide_save_ack_timeout_seconds,
        )
    except (AppIdeFilesystemError, OSError) as exc:
        unavailable: AppIdeRuntimeUnavailable
        if isinstance(exc, AppIdeFlushTimeout):
            unavailable = AppIdeRuntimeTimeout(str(exc))
        else:
            unavailable = AppIdeRuntimeUnavailable(str(exc))
        row.sync_status = "failed"
        row.sync_message = str(unavailable)
        session.add(row)
        session.flush()
        raise unavailable from exc
    try:
        source_files, source_directories = scan_workspace(workspace_path)
        dependencies = dependencies_from_package_json(source_files)
    except AppIdeFilesystemError as exc:
        row.sync_status = "failed"
        row.sync_message = str(exc)
        session.add(row)
        session.flush()
        raise

    if locked_workspace.project_id != row.project_id:
        raise AppIdeSessionNotFound("App workspace not found")
    try:
        updated = update_app_workspace(
            session,
            workspace=locked_workspace,
            actor_id=actor_id,
            expected_revision=row.workspace_revision,
            source_files=source_files,
            source_directories=source_directories,
            dependencies=dependencies,
            tool_name="app_ide_session.save",
        )
    except AppWorkspaceRevisionConflict as exc:
        session.rollback()
        conflict_row = _session_row(
            session,
            requested_workspace_id=requested_workspace_id,
            session_id=session_id,
            actor_id=actor_id,
            lock=True,
        )
        conflict_row.sync_status = "conflict"
        conflict_row.sync_message = str(exc)
        session.add(conflict_row)
        session.flush()
        raise
    row.workspace_id = updated.id
    row.workspace_revision = updated.revision
    row.sync_status = "saved"
    row.sync_message = None
    session.add(row)
    session.flush()
    _write_manifest(row, revoked=False)
    return updated


def stop_ide_session(
    session: Session,
    *,
    requested_workspace_id: uuid.UUID,
    session_id: uuid.UUID,
    actor_id: uuid.UUID,
) -> None:
    row = _session_row(
        session,
        requested_workspace_id=requested_workspace_id,
        session_id=session_id,
        actor_id=actor_id,
        lock=True,
    )
    if row.status != "active":
        return
    _revoke_manifest_if_present(row)
    _stop_row(row, now=datetime.now(timezone.utc))
    session.add(row)
    session.flush()


def get_ide_session(
    session: Session,
    *,
    requested_workspace_id: uuid.UUID,
    session_id: uuid.UUID,
    actor_id: uuid.UUID,
) -> AppIdeSession:
    return _session_row(
        session,
        requested_workspace_id=requested_workspace_id,
        session_id=session_id,
        actor_id=actor_id,
        lock=False,
    )


def ide_session_is_ready(row: AppIdeSession) -> bool:
    if row.status != "active" or _aware(row.expires_at) <= datetime.now(timezone.utc):
        return False
    return runtime_is_ready(_validated_workspace_path(row), session_id=row.id)


def renew_ide_session_authorization(row: AppIdeSession) -> None:
    """Renew the short gateway lease after the API rechecks current policy."""

    now = datetime.now(timezone.utc)
    row.renewed_at = now
    _write_manifest(row, revoked=False, authorization_time=now)


def _session_row(
    session: Session,
    *,
    requested_workspace_id: uuid.UUID,
    session_id: uuid.UUID,
    actor_id: uuid.UUID,
    lock: bool,
) -> AppIdeSession:
    statement = (
        select(AppIdeSession)
        .where(AppIdeSession.id == session_id)
        .where(col(AppIdeSession.model_id).is_(None))
        .where(AppIdeSession.requested_workspace_id == requested_workspace_id)
        .where(AppIdeSession.created_by == actor_id)
        .where(exact_branch_scope_clause(AppIdeSession))
    )
    if lock:
        statement = statement.with_for_update()
    row = session.exec(statement).one_or_none()
    if row is None:
        raise AppIdeSessionNotFound("App IDE session not found")
    return row


__all__ = [
    "AppIdeSessionError",
    "AppIdeSessionExpired",
    "AppIdeSessionLaunch",
    "AppIdeSessionNotFound",
    "AppIdeSessionStartError",
    "AppIdeRuntimeTimeout",
    "AppIdeRuntimeUnavailable",
    "MANIFEST_SCHEMA",
    "create_ide_session",
    "get_ide_session",
    "ide_session_is_ready",
    "renew_ide_session_authorization",
    "save_ide_session",
    "stop_ide_session",
]
