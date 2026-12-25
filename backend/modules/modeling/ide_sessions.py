"""Model source editing through the shared governed OpenVSCode runtime."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlmodel import Session, select

from backend.config import settings
from backend.core.ontology.branch_scope import current_project_branch_id, exact_branch_scope_clause
from backend.models.modeling.lifecycle import ModelAsset
from backend.models.workspaces.app_ide import AppIdeSession
from backend.modules.app_workspaces.ide_filesystem import (
    AppIdeFilesystemError,
    materialize_source_files,
    request_editor_flush,
    scan_workspace,
)
from backend.modules.app_workspaces.ide_runtime import (
    AppIdeSessionExpired,
    AppIdeSessionNotFound,
    _aware,
    _revoke_manifest_if_present,
    _session_ttl_seconds,
    _stop_row,
    _validated_workspace_path,
    _write_manifest,
    publish_session,
)
from backend.modules.modeling.errors import ModelAdmissionError
from backend.modules.modeling.source_draft import (
    MAX_TREE_BYTES,
    SourceTree,
    check_content,
    check_tree,
    clean_path,
    load_started_tree,
    locked_model,
    save_tree,
)


def validate_model_files(files: dict[str, str]) -> dict[str, str]:
    for path, content in files.items():
        clean_path(path)
        check_content(path, content)
    check_tree(SourceTree(revision=0, base_version_id=None, files=files))
    return files


def create_model_ide_session(
    session: Session,
    model: ModelAsset,
    *,
    actor_id: uuid.UUID,
    expected_revision: int,
) -> tuple[AppIdeSession, str]:
    locked = locked_model(session, model, expected_revision)
    tree = load_started_tree(locked)
    previous = list(
        session.exec(
            select(AppIdeSession)
            .where(AppIdeSession.model_id == locked.id)
            .where(AppIdeSession.created_by == actor_id)
            .where(AppIdeSession.status == "active")
            .where(exact_branch_scope_clause(AppIdeSession))
            .with_for_update()
        ).all()
    )
    now = datetime.now(timezone.utc)
    row = AppIdeSession(
        tenant_id=locked.tenant_id,
        project_id=locked.project_id,
        project_branch_id=current_project_branch_id(),
        requested_workspace_id=locked.id,
        model_id=locked.id,
        created_by=actor_id,
        workspace_revision=tree.revision,
        exchange_token_hash="",
        workspace_path="",
        expires_at=now + timedelta(seconds=_session_ttl_seconds()),
        renewed_at=now,
    )
    url = publish_session(
        session,
        row,
        previous=previous,
        materialize=lambda: materialize_source_files(
            validate_model_files(tree.files),
            shared_root=settings.app_ide_shared_root,
            session_id=row.id,
        ),
    )
    return row, url


def model_ide_session(
    session: Session,
    model: ModelAsset,
    *,
    session_id: uuid.UUID,
    actor_id: uuid.UUID,
    lock: bool = False,
) -> AppIdeSession:
    statement = (
        select(AppIdeSession)
        .where(AppIdeSession.id == session_id)
        .where(AppIdeSession.model_id == model.id)
        .where(AppIdeSession.project_id == model.project_id)
        .where(AppIdeSession.created_by == actor_id)
        .where(exact_branch_scope_clause(AppIdeSession))
    )
    if lock:
        statement = statement.with_for_update()
    row = session.exec(statement).one_or_none()
    if row is None or row.status != "active":
        raise AppIdeSessionNotFound("Model editor session not found")
    if _aware(row.expires_at) <= datetime.now(timezone.utc):
        raise AppIdeSessionExpired("Model editor session expired")
    return row


def save_model_ide_session(
    session: Session,
    model: ModelAsset,
    row: AppIdeSession,
) -> SourceTree:
    workspace = _validated_workspace_path(row)
    request_editor_flush(workspace, timeout_seconds=settings.app_ide_save_ack_timeout_seconds)
    try:
        files, _ = scan_workspace(
            workspace,
            validate_files=validate_model_files,
            max_total_bytes=MAX_TREE_BYTES,
            strip_scaffold=False,
        )
    except AppIdeFilesystemError as exc:
        raise ModelAdmissionError("source_workspace_invalid", str(exc), status_code=422) from exc
    locked = locked_model(session, model, row.workspace_revision)
    tree = load_started_tree(locked)
    for entry in tree.base_entries:
        if entry.editable:
            continue
        if any(
            path == entry.path
            or path.startswith(entry.path + "/")
            or entry.path.startswith(path + "/")
            for path in files
        ):
            raise ModelAdmissionError(
                "source_path_not_editable",
                f"{entry.path} is preserved in the base bundle",
            )
    if files != tree.files:
        tree.files = files
        tree = save_tree(session, locked, tree)
    row.workspace_revision = tree.revision
    row.sync_status = "saved"
    row.sync_message = None
    session.add(row)
    session.flush()
    _write_manifest(row, revoked=False)
    return tree


def stop_model_ide_session(session: Session, row: AppIdeSession) -> None:
    _revoke_manifest_if_present(row)
    _stop_row(row, now=datetime.now(timezone.utc))
    session.add(row)
    session.flush()
